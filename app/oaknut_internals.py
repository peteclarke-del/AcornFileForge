"""Bulk-copy helpers built on Oaknut's public copy API.

The workbench needs bulk-copy behaviour that Oaknut's ``oaknut.filesystem.copy``
module provides: preserving Acorn load and execute addresses across a directory
tree, ordering writes so a FileCore map stays compact, and walking a tree
post-order so directories are removed after their contents.

Oaknut describes a copy as ``FileCopy`` and ``DirectoryCopy`` objects. The
service modules pass around plain dictionaries that carry extra application
keys (``sourceName``, ``loaderRepairs``), so this module converts between the
two and keeps the rest of the application independent of Oaknut's classes:

* ``collect_copy_items`` and ``file_copy_item`` return dictionaries with the
  keys ``kind``, ``src``, ``dst``, ``data``, ``load``, ``exec``, ``access``,
  ``filetype``, ``datestamp`` and, for files on a storage-ordered source,
  ``_storage_key``. A directory is ``{"kind": "mkdir", "dst": ...}``. An
  address the source does not record is 0.
* ``write_copy_item`` and ``ensure_directory_chain`` hand the dictionary back
  to Oaknut's ``apply_copy``.

Only public Oaknut names are imported. ``tests/test_oaknut_internals.py``
checks them against the installed release and that no other module imports a
private Oaknut symbol.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from natsort import natsort_keygen, ns

from oaknut.filesystem import StorageOrdered
from oaknut.filesystem.copy import (
    CopyPlan,
    DirectoryCopy,
    FileCopy,
    apply_copy,
    plan_copy,
)

from .errors import DiskError


#: Sort key giving the natural catalogue order Oaknut's CLI presents.
natural_name_key = natsort_keygen(alg=ns.IGNORECASE)


def _as_dict(item: DirectoryCopy | FileCopy) -> dict[str, Any]:
    if isinstance(item, DirectoryCopy):
        return {"kind": "mkdir", "dst": item.dst}
    entry: dict[str, Any] = {
        "kind": "file",
        "src": item.src,
        "dst": item.dst,
        "data": item.data,
        "load": item.load_address or 0,
        "exec": item.exec_address or 0,
        "access": item.access,
        "filetype": item.filetype,
        "datestamp": item.datestamp,
    }
    if item.verbatim_name:
        entry["verbatim_name"] = True
    if item.storage_key is not None:
        entry["_storage_key"] = item.storage_key
    return entry


def _as_file_copy(item: dict[str, Any], dst_path: str) -> FileCopy:
    return FileCopy(
        src=str(item.get("src") or dst_path),
        dst=dst_path,
        data=item["data"],
        load_address=item.get("load", 0),
        exec_address=item.get("exec", 0),
        access=item.get("access"),
        filetype=item.get("filetype"),
        datestamp=item.get("datestamp"),
        storage_key=item.get("_storage_key"),
        verbatim_name=bool(item.get("verbatim_name")),
    )


def collect_copy_items(
    src_mount,
    src_bare: str,
    *,
    dst_mount,
    dst_bare: str,
    dst_slash: bool,
    recursive: bool,
    wildcards: bool = True,
) -> list[dict[str, Any]]:
    """Plan a copy and return its directories and files as dictionaries."""
    try:
        plan = plan_copy(
            src_mount,
            src_bare,
            dst_mount,
            dst_bare,
            into_directory=dst_slash,
            recursive=recursive,
            wildcards=wildcards,
        )
    except Exception as exc:
        if type(exc).__module__.startswith("oaknut"):
            raise DiskError(str(exc)) from exc
        raise
    return [_as_dict(item) for item in plan.items]


def file_copy_item(src_mount, src_path: str, dst_path: str) -> dict[str, Any]:
    """Read one file, with its Acorn metadata, as a copy dictionary.

    Oaknut plans a single file through the source mount itself, so the
    destination is not consulted.
    """
    plan = plan_copy(
        src_mount, src_path, src_mount, src_path, recursive=False, wildcards=False
    )
    files = [item for item in plan.items if isinstance(item, FileCopy)]
    if len(files) != 1:
        raise DiskError(f"Cannot read {src_path} as a single file.")
    entry = _as_dict(files[0])
    entry["dst"] = dst_path
    return entry


def in_storage_order(src_mount, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Directories first, then files in the source's whole-disc storage order."""
    if not isinstance(src_mount, StorageOrdered):
        return items
    directories = [item for item in items if item["kind"] == "mkdir"]
    files = sorted(
        (item for item in items if item["kind"] == "file"),
        key=lambda item: item["_storage_key"],
    )
    return [*directories, *files]


def ensure_directory_chain(dst_mount, bare: str) -> None:
    """Create a destination directory and any missing parents."""
    apply_copy(CopyPlan(items=[DirectoryCopy(bare)]), dst_mount)


def write_copy_item(
    dst_mount, dst_path: str, item: dict[str, Any], force: bool, *, access_override=None
) -> None:
    """Write one file dictionary into a mounted filesystem."""
    plan = CopyPlan(items=[_as_file_copy(item, dst_path)])
    try:
        apply_copy(plan, dst_mount, overwrite=force, access_override=access_override)
    except Exception as exc:
        if type(exc).__module__.startswith("oaknut") and type(exc).__name__ == "CopyError":
            raise DiskError(str(exc)) from exc
        raise


def walk_post_order(mount, path: str) -> Iterator[str]:
    """Yield every descendant path of *path*, children before parents."""
    if not mount.stat(path).is_dir:
        yield path
        return
    for child in mount.iter_entries(path):
        yield from walk_post_order(mount, child.path)
    yield path


__all__ = [
    "collect_copy_items",
    "ensure_directory_chain",
    "file_copy_item",
    "in_storage_order",
    "natural_name_key",
    "walk_post_order",
    "write_copy_item",
]
