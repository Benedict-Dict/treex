"""A walk stays inside the folder it was asked to read, even while folders are being replaced."""

import os
import sqlite3
import tempfile
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from treex.platforms import filesystem
from treex.scanning.scan import ScanOptions, build_index, retry_index


class TraversalCase(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory(prefix="treex-test-")
        self.addCleanup(storage.cleanup)
        self.base = Path(storage.name).resolve()
        self.root = self.base / "root"
        self.folder = self.root / "folder"
        self.folder.mkdir(parents=True)
        (self.folder / "own").write_bytes(b"own" * 3000)
        self.db = self.base / "index.sqlite"

    def scan(self, **settings):
        return build_index(ScanOptions(root=self.root, db=self.db, **settings))

    def nodes(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            return {Path(row["path"]): dict(row) for row in db.execute("SELECT * FROM nodes")}

    def assert_skipped(self, node, reason):
        self.assertEqual(node["skip_reason"], reason)
        self.assertEqual((node["size_total"], node["apparent_total"], node["file_count"]), (0, 0, 0))


class ReplacedFolderTests(TraversalCase):
    def setUp(self):
        super().setUp()
        self.foreign = self.base / "foreign"
        (self.foreign / "nested").mkdir(parents=True)
        (self.foreign / "secret").write_bytes(b"secret" * 3000)
        (self.foreign / "nested" / "deep secret").touch()

    def link(self):
        self.folder.rename(self.base / "original")
        self.folder.symlink_to(self.foreign, target_is_directory=True)

    def junction(self):
        import _winapi
        self.folder.rename(self.base / "original")
        _winapi.CreateJunction(str(self.foreign), str(self.folder))

    def real_folder(self):
        # The original stays alive, so its inode cannot be given to the replacement.
        self.folder.rename(self.base / "original")
        self.foreign.rename(self.folder)

    def replacing(self, target, replace):
        """Replace a folder after it was listed and right before it is opened."""
        opened = filesystem.open_directory
        pending = [replace]

        def open_directory(path, *args):
            if path == str(target) and pending:
                pending.pop()()
            return opened(path, *args)

        self.addCleanup(lambda: self.assertEqual(pending, [], "The folder was never opened"))
        return patch.object(filesystem, "open_directory", open_directory)

    def assert_nothing_foreign(self):
        names = {path.name for path in self.nodes()}
        self.assertTrue(names.isdisjoint({"secret", "nested", "deep secret"}), names)

    def check_full_scan(self, replace):
        with self.replacing(self.folder, replace):
            result = self.scan()
        self.assert_nothing_foreign()
        node = self.nodes()[self.folder]
        self.assertIsNotNone(node["error"])
        self.assertEqual((node["size_total"], node["file_count"]), (0, 0))
        self.assertEqual(result["error_count"], 1)

    @unittest.skipIf(os.name == "nt", "creating symlinks on Windows requires extra privileges")
    def test_symlink_is_not_followed(self):
        self.check_full_scan(self.link)

    @unittest.skipUnless(os.name == "nt", "NTFS junctions")
    def test_junction_is_not_followed(self):
        self.check_full_scan(self.junction)

    def test_another_real_folder_is_not_entered(self):
        self.check_full_scan(self.real_folder)

    @unittest.skipIf(os.name == "nt", "Windows does not rename a folder that is being read")
    def test_replaced_parent_does_not_redirect_its_children(self):
        (self.folder / "nested").mkdir()
        with self.replacing(self.folder / "nested", self.link):
            self.scan()
        self.assertTrue(self.folder.is_symlink())
        names = {path.name for path in self.nodes()}
        self.assertTrue(names.isdisjoint({"secret", "deep secret"}), names)

    def test_folder_retry_does_not_enter_a_replacement(self):
        generation = self.scan()["scanned_at"]
        node = self.nodes()[self.folder]["id"]
        with self.replacing(self.folder, self.real_folder):
            try:
                retry_index(ScanOptions(root=self.root, db=self.db), node, generation)
            except (OSError, ValueError):
                pass  # Refusing the retry is as safe as recording an error.
        self.assert_nothing_foreign()


class SimulatedIdentityTests(TraversalCase):
    def simulate(self, identities):
        """Report other device and inode numbers for some folders and, for a device, everything below."""
        metadata, opened = filesystem.metadata, filesystem.open_directory

        def simulated(path, entry=None, **options):  # Windows has no dir_fd.
            info = metadata(path, entry, **options)
            for folder, change in identities.items():
                current = Path(os.fspath(path))
                if current == folder or ("st_dev" in change and folder in current.parents):
                    fields = {name: getattr(info, name) for name in dir(info) if not name.startswith("_")}
                    return types.SimpleNamespace(**{**fields, **change})
            return info

        def open_real(path, identity, parent_fd):
            # The open folder is compared with the listed one, and only the listing is simulated.
            info = metadata(path)
            return opened(path, (info.st_dev, info.st_ino), parent_fd)

        for name, function in (("metadata", simulated), ("open_directory", open_real)):
            patcher = patch.object(filesystem, name, function)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_other_device_is_entered_only_on_request(self):
        mounted = self.root / "mounted"
        mounted.mkdir()
        (mounted / "stored").write_bytes(b"stored" * 3000)
        self.simulate({mounted: {"st_dev": filesystem.metadata(str(self.root)).st_dev + 1}})

        limited = self.scan()
        nodes = self.nodes()
        self.assert_skipped(nodes[mounted], "device_boundary")
        self.assertNotIn(mounted / "stored", nodes)
        self.assertIn(self.folder / "own", nodes)
        self.assertEqual((limited["file_count"], limited["error_count"]), (1, 0))

        crossed = self.scan(cross_devices=True)
        nodes = self.nodes()
        self.assertIsNone(nodes[mounted]["skip_reason"])
        self.assertIn(mounted / "stored", nodes)
        self.assertEqual(nodes[mounted]["file_count"], 1)
        self.assertGreater(nodes[mounted]["size_total"], 0)
        self.assertEqual(crossed["file_count"], 2)

    def test_directory_reached_twice_is_walked_once(self):
        alias = self.root / "alias"
        alias.mkdir()
        (alias / "own").write_bytes((self.folder / "own").read_bytes())
        self.simulate({alias: {"st_ino": filesystem.metadata(str(self.folder)).st_ino}})

        result = self.scan()
        nodes = self.nodes()
        # The order of a directory listing is not defined, so either path can come first.
        skipped, walked = sorted((nodes[alias], nodes[self.folder]), key=lambda node: node["file_count"])
        self.assert_skipped(skipped, "directory_alias")
        self.assertIsNone(walked["skip_reason"])
        self.assertEqual(walked["file_count"], 1)
        self.assertEqual((result["file_count"], result["error_count"]), (1, 0))
        self.assertEqual(result["size_total"], walked["size_total"])


@unittest.skipIf(os.name == "nt", "macOS paths")
class MacOSExclusionTests(unittest.TestCase):
    SERVICES = {"/System/Volumes/" + name for name in ("Preboot", "Recovery", "Update", "VM")}
    ALWAYS = {"/dev", "/private/var/vm"}

    def excluded(self, root, include_volumes=False):
        from treex.platforms.macos import excluded_paths
        return {os.fspath(path) for path in excluded_paths(root, include_volumes)}

    def test_whole_disk_skips_the_second_view_of_data_and_service_volumes(self):
        excluded = self.excluded("/")
        self.assertLessEqual({"/System/Volumes/Data", "/Volumes"} | self.SERVICES | self.ALWAYS, excluded)
        self.assertTrue(excluded.isdisjoint({"/", "/System", "/System/Volumes", "/Users", "/private"}))

    def test_include_volumes_lifts_only_volumes(self):
        for root in ("/", "/Users"):
            with self.subTest(root=root):
                self.assertEqual(self.excluded(root) - self.excluded(root, True), {"/Volumes"})
                self.assertLessEqual(self.excluded(root, True), self.excluded(root))

    def test_other_roots_do_not_exclude_system_volumes(self):
        for root in ("/Users", "/System/Volumes/Data", "/System/Volumes/Data/Users"):
            with self.subTest(root=root):
                excluded = self.excluded(root)
                self.assertFalse([path for path in excluded if path.startswith("/System/Volumes")])
                self.assertLessEqual({"/Volumes"} | self.ALWAYS, excluded)


if __name__ == "__main__":
    unittest.main()
