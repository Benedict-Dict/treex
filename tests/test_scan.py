import errno
import json
import multiprocessing
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from treex.platforms import filesystem
from treex.scanning.scan import ScanOptions, Scanner, build_index, retry_index, sqlite_text


def publish_paused(options, reached, release):
    replace = os.replace

    def pause(source, target):
        reached.set()
        if not release.wait(20):
            raise TimeoutError("Publication did not resume")
        replace(source, target)

    with patch("treex.scanning.publication.os.replace", pause):
        build_index(options)


class ScanTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory(prefix="treex-test-")
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name) / "root"
        self.root.mkdir()
        self.db = Path(storage.name) / "index.sqlite"

    def scan(self, **flags):
        return build_index(ScanOptions(root=self.root, db=self.db, **flags))

    def indexed_nodes(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            return {node["name"]: node for node in db.execute("SELECT * FROM nodes")}

    def test_concurrent_full_and_retry_cannot_replace_the_winner(self):
        (self.root / "branch").mkdir()
        initial = self.scan()
        node = self.indexed_nodes()["branch"]["id"]
        options = ScanOptions(root=self.root, db=self.db)
        context = multiprocessing.get_context("spawn")
        reached, release = context.Event(), context.Event()
        writer = context.Process(target=publish_paused, args=(options, reached, release))
        writer.start()
        try:
            self.assertTrue(reached.wait(10))
            (self.root / "late").touch()
            with self.assertRaisesRegex(ValueError, "The index changed"):
                build_index(options)
            with self.assertRaisesRegex(ValueError, "The index changed"):
                retry_index(options, node, initial["scanned_at"])
        finally:
            release.set()
            writer.join(10)
        self.assertEqual(writer.exitcode, 0)
        self.assertNotIn("late", self.indexed_nodes())
        self.scan()
        self.assertIn("late", self.indexed_nodes())

    def test_excluded_root_is_rejected_without_replacing_index(self):
        (self.root / "child").touch()
        self.scan()
        previous = self.db.read_bytes()
        for exclusion in (".", str(self.root), "child/.."):
            with self.subTest(exclusion=exclusion), self.assertRaises(ValueError):
                self.scan(exclude=(exclusion,))
            self.assertEqual(self.db.read_bytes(), previous)

    def test_metadata_tree_and_hard_links(self):
        children = self.root / "folder"
        children.mkdir()
        empty = children / "empty"
        empty.mkdir()
        original = children / "fichier accentué 🐾"
        original.write_bytes(b"one" * 8192)
        duplicate = self.root / "hard link"
        os.link(original, duplicate)
        hidden = children / ".secret"
        hidden.write_bytes(b"two" * 4096)
        excluded = self.root / "excluded"
        excluded.mkdir()
        (excluded / "unseen").touch()

        result = self.scan(exclude=("excluded",))
        nodes = self.indexed_nodes()
        payload = original.stat()
        allocated = filesystem.allocated_size(filesystem.metadata(str(original)))
        total = allocated + filesystem.allocated_size(filesystem.metadata(str(hidden)))

        self.assertEqual(result["file_count"], 3)
        self.assertEqual(result["size_total"], total)
        self.assertEqual(result["node_count"], 6)
        self.assertEqual(result["error_count"], 0)
        self.assertEqual(nodes["empty"]["size_total"], 0)
        self.assertEqual(nodes["empty"]["file_count"], 0)
        self.assertEqual(nodes[".secret"]["is_hidden"], 1)
        self.assertEqual(nodes[original.name]["apparent_size"], payload.st_size)
        self.assertEqual(nodes[original.name]["size_own"], allocated)
        self.assertEqual(nodes["hard link"]["size_own"], allocated)
        self.assertEqual(nodes[original.name]["parent_id"], nodes["folder"]["id"])
        self.assertAlmostEqual(nodes[original.name]["modified"], payload.st_mtime, places=6)
        self.assertEqual(nodes[original.name]["uid"], None if os.name == "nt" else payload.st_uid)
        self.assertEqual(nodes[original.name]["mode"], None if os.name == "nt" else payload.st_mode)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            stored = {key: json.loads(value) for key, value in db.execute("SELECT * FROM meta")}
            self.assertEqual(stored, result)

    @unittest.skipIf(os.name == "nt", "creating symlinks on Windows requires extra privileges")
    def test_symlinks_are_indexed_without_traversal(self):
        (self.root / "child").touch()
        link = self.root.parent / "alias"
        link.symlink_to(self.root, target_is_directory=True)
        result = build_index(ScanOptions(root=link, db=self.db))
        self.assertEqual(result["node_count"], 1)
        self.assertEqual(self.indexed_nodes()["alias"]["type"], "symlink")
        (self.root / "loop").symlink_to(self.root, target_is_directory=True)
        self.assertEqual(self.scan()["node_count"], 3)
        self.assertEqual(self.indexed_nodes()["loop"]["type"], "symlink")

    @unittest.skipUnless(os.name == "nt", "Windows attributes and NTFS junctions")
    def test_windows_hidden_attributes_and_junctions(self):
        import _winapi
        import ctypes
        from ctypes import wintypes

        hidden = self.root / "hidden.txt"
        hidden.write_bytes(b"x" * 65536)
        set_attributes = ctypes.WinDLL("kernel32", use_last_error=True).SetFileAttributesW
        set_attributes.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        set_attributes.restype = wintypes.BOOL
        if not set_attributes(str(hidden), stat.FILE_ATTRIBUTE_HIDDEN):
            raise ctypes.WinError(ctypes.get_last_error())
        junction = self.root / "loop"
        _winapi.CreateJunction(str(self.root), str(junction))

        self.assertEqual(self.scan(cross_devices=True)["node_count"], 3)
        nodes = self.indexed_nodes()
        self.assertEqual(nodes["loop"]["type"], "symlink")
        self.assertEqual(nodes["loop"]["skip_reason"], "reparse_point")
        self.assertEqual(nodes[hidden.name]["is_hidden"], 1)
        self.assertEqual(nodes[hidden.name]["apparent_size"], 65536)
        self.assertGreater(nodes[hidden.name]["size_own"], 0)
        self.assertIsNotNone(nodes[hidden.name]["created"])
        self.assertEqual(build_index(ScanOptions(root=junction, db=self.db))["node_count"], 1)

    @unittest.skipUnless(os.name == "nt", "Windows drive attributes")
    def test_windows_drive_root_is_visible_despite_its_hidden_attribute(self):
        drive = os.environ["SystemDrive"] + "\\"
        info = filesystem.metadata(drive)
        self.assertTrue(info.st_flags & stat.FILE_ATTRIBUTE_HIDDEN)
        self.assertFalse(filesystem.is_hidden(drive, info))
        self.assertTrue(filesystem.is_hidden("folder", info))

    def test_hard_link_counts_once_per_subtree_and_logical_size_counts_every_entry(self):
        left = self.root / "left"
        right = self.root / "right"
        left.mkdir()
        right.mkdir()
        data = left / "data"
        data.write_bytes(b"data" * 8192)
        os.link(data, left / "copy")
        os.link(data, right / "copy")

        result = self.scan()
        nodes = self.indexed_nodes()
        allocated = filesystem.allocated_size(filesystem.metadata(str(data)))
        logical = data.stat().st_size
        self.assertEqual(result["size_total"], allocated)
        self.assertEqual(nodes["left"]["size_total"], allocated)
        self.assertEqual(nodes["right"]["size_total"], allocated)
        self.assertEqual(nodes["left"]["apparent_total"], 2 * logical)
        self.assertEqual(nodes["right"]["apparent_total"], logical)
        self.assertEqual(result["apparent_total"], 3 * logical)

    def test_50_000_small_files(self):
        wide = self.root / "wide"
        wide.mkdir()
        each = b"x"
        for number in range(50_000):
            (wide / f"{number}.txt").write_bytes(each)
        with os.scandir(wide) as entries:
            expected_size = sum(filesystem.allocated_size(filesystem.metadata(entry.path, entry)) for entry in entries)

        result = self.scan()
        self.assertEqual(result["node_count"], 50_002)
        self.assertEqual(result["file_count"], 50_000)
        self.assertEqual(result["size_total"], expected_size)

    @unittest.skipUnless(sys.platform == "darwin", "macOS packages and flags")
    def test_macos_bundles_and_hidden_flag(self):
        app = self.root / "Example.app"
        contents = app / "Contents"
        contents.mkdir(parents=True)
        program = contents / "program"
        program.write_bytes(b"program" * 2048)
        flagged = self.root / "flagged"
        flagged.touch()
        os.chflags(flagged, stat.UF_HIDDEN)

        collapsed = self.scan()
        rows = self.indexed_nodes()
        self.assertEqual(rows[app.name]["type"], "bundle")
        self.assertEqual(rows[app.name]["size_total"], program.stat().st_blocks * 512)
        self.assertEqual(rows[app.name]["file_count"], 1)
        self.assertEqual(rows[flagged.name]["is_hidden"], 1)
        self.assertNotIn(program.name, rows)

        expanded = self.scan(follow_bundles=True)
        self.assertEqual(self.indexed_nodes()[program.name]["type"], "file")
        self.assertEqual(expanded["node_count"], collapsed["node_count"] + 2)
        self.assertEqual(expanded["size_total"], collapsed["size_total"])
        self.assertEqual(expanded["file_count"], collapsed["file_count"])

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() != 0, "checks POSIX permissions without root")
    def test_permission_denied_and_metadata_of_unreadable_file(self):
        blocked = self.root / "blocked"
        blocked.mkdir()
        (blocked / "child").touch()
        blocked.chmod(0)
        self.addCleanup(blocked.chmod, 0o700)
        file = self.root / "unreadable"
        file.write_bytes(b"metadata only")
        file.chmod(0)

        result = self.scan()
        rows = self.indexed_nodes()
        self.assertEqual(result["access_error_count"], 1)
        self.assertEqual(result["error_count"], 1)
        self.assertIn(f"errno {errno.EACCES}", rows["blocked"]["error"])
        self.assertNotIn("child", rows)
        self.assertEqual(rows["unreadable"]["apparent_size"], 13)
        self.assertIsNone(rows["unreadable"]["error"])

    def test_file_disappearing_during_scan(self):
        file = self.root / "vanishes"
        file.touch()
        (self.root / "survives").touch()
        visit = Scanner.visit

        def remove_before_visit(scanner, name, *args, **kwargs):
            if name == file.name:
                file.unlink()
            return visit(scanner, name, *args, **kwargs)

        with patch.object(Scanner, "visit", remove_before_visit):
            result = self.scan()

        rows = self.indexed_nodes()
        self.assertIn(f"errno {errno.ENOENT}", rows[file.name]["error"])
        self.assertIn("survives", rows)
        self.assertEqual(result["error_count"], 1)
        self.assertEqual(result["access_error_count"], 0)

    @unittest.skipIf(os.name == "nt", "the fixture uses POSIX descriptors")
    def test_iterative_walk_beyond_python_recursion_limit(self):
        import resource
        # macOS starts apps with a soft limit of 256 descriptors. The scanner needs two per level.
        limits = resource.getrlimit(resource.RLIMIT_NOFILE)
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, limits[1]))
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, limits)
        depth = 1100
        created = 0
        folder = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)

        def move(name):
            nonlocal folder
            target = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=folder)
            os.close(folder)
            folder = target

        try:
            for _ in range(depth):
                os.mkdir("d", dir_fd=folder)
                move("d")
                created += 1
            os.close(os.open("leaf", os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=folder))
            self.assertEqual(self.scan()["node_count"], depth + 2)
        finally:
            if created == depth:
                os.unlink("leaf", dir_fd=folder)
            for _ in range(created):
                move("..")
                os.rmdir("d", dir_fd=folder)
            os.close(folder)

    @unittest.skipIf(os.name == "nt", "checks POSIX file names as bytes")
    def test_surrogateescape_can_roundtrip_through_sqlite(self):
        raw = b"invalid-\xff"
        name = os.fsdecode(raw)
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE names (name TEXT)")
            db.execute("INSERT INTO names VALUES (?)", (sqlite_text(name),))
            self.assertEqual(db.execute("SELECT name FROM names").fetchone()[0], raw)

    def test_scan_can_replace_index_and_excludes_own_output(self):
        self.db = self.root / "index.sqlite"
        self.scan()
        (self.root / "new").touch()
        if os.name == "nt":
            self.assertEqual(self.scan()["node_count"], 2)
        else:
            with closing(sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)) as old:
                old.execute("BEGIN")
                self.assertEqual(old.execute("SELECT COUNT(*) FROM nodes").fetchone()[0], 1)
                self.assertEqual(self.scan()["node_count"], 2)
                self.assertEqual(old.execute("SELECT COUNT(*) FROM nodes").fetchone()[0], 1)
        self.assertEqual(set(self.indexed_nodes()), {self.root.name, "new"})
        self.assertTrue(self.scan()["history"]["empty"])

    def test_failed_scan_preserves_previous_index_and_cleans_up(self):
        self.scan()
        before = self.db.read_bytes()
        (self.root / "new").touch()

        def halt(event):
            if event.visited:
                raise RuntimeError("simulated scan failure")

        with self.assertRaisesRegex(RuntimeError, "simulated scan failure"):
            build_index(ScanOptions(root=self.root, db=self.db), progress=halt)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(list(self.db.parent.glob(".index.sqlite.treex-*")))

    def test_refuses_to_replace_unrelated_file(self):
        self.db.write_bytes(b"keep me")
        with self.assertRaisesRegex(ValueError, "is not a Treex index"):
            self.scan()
        self.assertEqual(self.db.read_bytes(), b"keep me")


if __name__ == "__main__":
    unittest.main()
