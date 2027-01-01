from __future__ import annotations

import ast
import unittest
from pathlib import Path

from app import oaknut_internals
from app.errors import DiskError


APP_ROOT = Path(__file__).resolve().parent.parent / "app"
ADAPTER = APP_ROOT / "oaknut_internals.py"


def _private_oaknut_imports(source: Path) -> list[str]:
    """Return private Oaknut names imported by one module."""
    tree = ast.parse(source.read_text(encoding="utf-8"))
    borrowed: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        if node.module != "oaknut" and not node.module.startswith("oaknut."):
            continue
        borrowed.extend(
            alias.name for alias in node.names if alias.name.startswith("_")
        )
    return borrowed


class OaknutAdapterTests(unittest.TestCase):
    """The adapter must rest on Oaknut's public copy API and stay contained."""

    def test_the_adapter_imports_no_private_oaknut_name(self) -> None:
        """An Oaknut upgrade cannot break a name the adapter never borrowed."""
        self.assertEqual(_private_oaknut_imports(ADAPTER), [])

    def test_the_public_copy_api_is_present_in_the_pinned_release(self) -> None:
        from oaknut.filesystem import copy

        for name in ("plan_copy", "apply_copy", "CopyPlan", "FileCopy", "DirectoryCopy"):
            with self.subTest(name=name):
                self.assertIn(name, copy.__all__)

    def _adfs_image(self, directory: Path, name: str, files: dict[str, bytes]):
        from oaknut.adfs import ADFS, ADFS_S

        path = directory / name
        with ADFS.create_file(path, ADFS_S) as disc:
            root = disc.root
            for leaf, data in files.items():
                (root / leaf).write_bytes(data)
        return path

    def test_a_tree_copy_keeps_acorn_addresses_and_order(self) -> None:
        import tempfile

        from oaknut.disc.mount import resolve_mount

        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            source = self._adfs_image(directory, "a.adl", {"ALPHA": b"one", "BETA": b"two"})
            target = self._adfs_image(directory, "b.adl", {})
            with resolve_mount(f"{source}:$") as src, resolve_mount(
                f"{target}:$", writable=True
            ) as dst:
                src_meta = src.mount.acorn_meta("$.ALPHA")
                items = oaknut_internals.collect_copy_items(
                    src.mount,
                    "$",
                    dst_mount=dst.mount,
                    dst_bare="$",
                    dst_slash=True,
                    recursive=True,
                    wildcards=False,
                )
                files = [item for item in items if item["kind"] == "file"]
                self.assertEqual(sorted(item["dst"] for item in files), ["$.ALPHA", "$.BETA"])
                for item in oaknut_internals.in_storage_order(src.mount, items):
                    if item["kind"] == "mkdir":
                        oaknut_internals.ensure_directory_chain(dst.mount, item["dst"])
                    else:
                        oaknut_internals.write_copy_item(
                            dst.mount, item["dst"], item, False
                        )
                self.assertEqual(dst.mount.read_bytes("$.ALPHA"), b"one")
                copied = dst.mount.acorn_meta("$.ALPHA")
                self.assertEqual(copied.load_address, src_meta.load_address)
                self.assertEqual(copied.exec_address, src_meta.exec_address)

    def test_a_single_file_item_carries_the_caller_destination(self) -> None:
        import tempfile

        from oaknut.disc.mount import resolve_mount

        with tempfile.TemporaryDirectory() as raw:
            source = self._adfs_image(Path(raw), "a.adl", {"ALPHA": b"one"})
            with resolve_mount(f"{source}:$") as src:
                item = oaknut_internals.file_copy_item(src.mount, "$.ALPHA", "GAMES.ALPHA")
        self.assertEqual(item["kind"], "file")
        self.assertEqual(item["dst"], "GAMES.ALPHA")
        self.assertEqual(item["data"], b"one")
        self.assertIsInstance(item["load"], int)

    def test_overwriting_needs_force(self) -> None:
        import tempfile

        from oaknut.disc.mount import resolve_mount

        with tempfile.TemporaryDirectory() as raw:
            source = self._adfs_image(Path(raw), "a.adl", {"ALPHA": b"one"})
            with resolve_mount(f"{source}:$", writable=True) as src:
                item = oaknut_internals.file_copy_item(src.mount, "$.ALPHA", "$.ALPHA")
                with self.assertRaises(DiskError):
                    oaknut_internals.write_copy_item(src.mount, "$.ALPHA", item, False)
                oaknut_internals.write_copy_item(src.mount, "$.ALPHA", item, True)

    def test_walk_post_order_lists_children_before_parents(self) -> None:
        import tempfile

        from oaknut.disc.mount import resolve_mount

        with tempfile.TemporaryDirectory() as raw:
            source = self._adfs_image(Path(raw), "a.adl", {"ALPHA": b"one"})
            with resolve_mount(f"{source}:$") as src:
                self.assertEqual(
                    list(oaknut_internals.walk_post_order(src.mount, "$")),
                    ["$.ALPHA", "$"],
                )

    def test_the_natural_key_sorts_numbers_and_ignores_case(self) -> None:
        names = ["file10", "File2", "file1"]
        self.assertEqual(
            sorted(names, key=oaknut_internals.natural_name_key),
            ["file1", "File2", "file10"],
        )

    def test_no_other_module_reaches_into_the_private_oaknut_api(self) -> None:
        """Borrowing private names is contained to one reviewed module."""
        offenders: dict[str, list[str]] = {}
        for source in sorted(APP_ROOT.rglob("*.py")):
            if source == ADAPTER:
                continue
            borrowed = _private_oaknut_imports(source)
            if borrowed:
                offenders[str(source.relative_to(APP_ROOT.parent))] = borrowed
        self.assertEqual(
            offenders,
            {},
            "private Oaknut symbols must be imported through "
            "app/oaknut_internals.py so an upgrade has one place to review",
        )

    def test_the_adapter_exports_only_public_names(self) -> None:
        for name in oaknut_internals.__all__:
            with self.subTest(name=name):
                self.assertFalse(name.startswith("_"))
                self.assertTrue(hasattr(oaknut_internals, name))


if __name__ == "__main__":
    unittest.main()
