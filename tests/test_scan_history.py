import errno
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from treex.api.routes import TreexAPI
from treex.platforms import filesystem
from treex.scanning.scan import COMPUTER_ROOT, ScanOptions, build_index, retry_index


class ScanHistoryTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.base = Path(storage.name).resolve()
        self.root = self.base / "root"
        self.root.mkdir()
        self.options = ScanOptions(root=self.root, db=self.base / "index.sqlite")
        self.api = TreexAPI(self.options.db)

    def page(self, query=""):
        return self.api.get_resource("/api/history", query)

    def test_comparison_filters_files_and_keeps_both_size_metrics(self):
        folder = self.root / "media"
        folder.mkdir()
        grew, shrank, changed, removed, moved = [folder / name for name in
                                                  ("grew", "shrank", "changed", "removed", "moved")]
        for file in (grew, shrank, changed, removed, moved):
            file.write_bytes(os.urandom(8192))
            os.utime(file, (1000, 1000))
        track_move = getattr(filesystem.metadata(str(moved)), "st_birthtime", None) is not None
        baseline = build_index(self.options)
        self.assertEqual(self.page()["history"]["status"], "baseline")
        grew.write_bytes(os.urandom(32768))
        shrank.write_bytes(os.urandom(2))
        os.utime(changed, (2000, 2000))
        removed.unlink()
        moved.rename(folder / "renamed")
        (self.root / "added").write_bytes(b"0123456")
        last = build_index(self.options)
        self.assertEqual(last["history"]["before"], baseline["full_scanned_at"])
        self.assertEqual(last["history"]["after"], last["full_scanned_at"])

        folders = self.page("metric=logical")["items"]
        row = next(item for item in folders if item["path"] == str(folder))
        files = self.page(f"view=files&metric=logical&folder={row['id']}")["items"]
        files = {Path(item["path"]).name: item for item in files}
        self.assertNotIn("added", files)
        self.assertEqual((files["grew"]["status"], files["grew"]["delta"]), ("grown", 24576))
        self.assertEqual((files["shrank"]["status"], files["shrank"]["delta"]), ("shrunk", -8190))
        self.assertEqual((files["changed"]["status"], files["changed"]["delta"]), ("modified", 0))
        self.assertEqual((files["removed"]["status"], files["removed"]["delta"]), ("removed", -8192))
        if track_move:
            self.assertEqual((files["renamed"]["status"], files["renamed"]["old_path"]), ("moved", str(moved)))
        else:
            self.assertEqual(files["renamed"]["status"], "added")
        self.assertGreaterEqual(files["grew"]["allocated_after"], 0)
        filtered = self.page("view=files&metric=logical&status=grown&limit=1")
        self.assertEqual([(item["path"], item["delta"]) for item in filtered["items"]], [(str(grew), 24576)])
        self.assertIsNone(filtered["next_offset"])
        first = self.page("view=files&limit=1")
        second = self.page(f"view=files&limit=1&offset={first['next_offset']}")
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])

    def test_loss_of_access_is_not_removal_and_retry_keeps_the_complete_scan(self):
        blocked = self.root / "blocked"
        blocked.mkdir()
        sample = blocked / "sample"
        sample.write_bytes(b"before")
        build_index(self.options)
        open_directory = filesystem.open_directory

        def denied(path, identity, parent_fd):
            if path == str(blocked):
                raise PermissionError(errno.EACCES, "fixture")
            return open_directory(path, identity, parent_fd)

        with patch.object(filesystem, "open_directory", side_effect=denied):
            last = build_index(self.options)
        self.assertEqual(self.page("view=files")["items"], [])
        self.assertEqual([row["path"] for row in self.page("view=coverage")["items"]], [str(blocked)])
        with self.api.index.connect() as db:
            folder_id = db.execute("SELECT id FROM nodes WHERE path = ?", (str(blocked),)).fetchone()[0]
        retry_index(self.options, folder_id, last["scanned_at"])
        self.assertEqual(self.page()["history"], last["history"])
        sample.write_bytes(b"after retry and before the next full scan")
        updated = build_index(self.options)
        self.assertEqual(updated["history"]["before"], last["full_scanned_at"])
        self.assertEqual(self.page("view=files")["items"], [])
        self.assertEqual([row["path"] for row in self.page("view=coverage")["items"]], [str(blocked)])

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_directory_permissions_change_without_size_change(self):
        folder = self.root / "folder"
        folder.mkdir(mode=0o700)
        build_index(self.options)
        folder.chmod(0o711)
        build_index(self.options)
        rows = self.page("view=folders&status=modified")["items"]
        self.assertEqual([(row["path"], row["delta"]) for row in rows], [(str(folder), 0)])
        self.assertEqual(self.page("view=files")["items"], [])
        self.assertTrue(build_index(self.options)["history"]["empty"])

    def test_repeated_read_error_with_different_partial_totals(self):
        blocked = self.root / "blocked"
        blocked.mkdir()
        (blocked / "sample").write_bytes(b"unchanged")
        original = filesystem.open_directory

        @contextmanager
        def partial(path, *args):
            with original(path, *args) as (fd, entries):
                def interrupted():
                    if read_sample:
                        yield from entries
                    raise OSError(errno.EIO, "fixture")

                yield fd, interrupted() if path == str(blocked) else entries

        with patch.object(filesystem, "open_directory", partial):
            read_sample = True
            build_index(self.options)
            for read_sample in (False, True):
                build_index(self.options)
                self.assertEqual(self.page("metric=logical")["items"], [])
                self.assertEqual(self.page("view=files")["items"], [])
                coverage = self.page("view=coverage")["items"]
                self.assertEqual([(row["path"], row["reason"]) for row in coverage],
                                 [(str(blocked), "scan_error")])

    def test_equal_partial_totals_with_different_hard_links_are_not_growth(self):
        blocked = self.root / "blocked"
        blocked.mkdir()
        for name in ("shared", "private"):
            (blocked / name).write_bytes(os.urandom(8192))
        os.link(blocked / "shared", self.root / "outside")
        original = filesystem.open_directory

        @contextmanager
        def partial(path, *args):
            with original(path, *args) as (fd, entries):
                def interrupted():
                    yield next(entry for entry in entries if entry.name == visible)
                    raise OSError(errno.EIO, "fixture")

                yield fd, interrupted() if path == str(blocked) else entries

        with patch.object(filesystem, "open_directory", partial):
            visible = "shared"
            previous = build_index(self.options)
            for visible in ("private", "shared"):
                current = build_index(self.options)
                self.assertNotEqual(previous["size_total"], current["size_total"])
                self.assertEqual(self.page()["items"], [])
                self.assertEqual(self.page("view=files")["items"], [])
                gaps = self.page("view=coverage")["items"]
                self.assertEqual([(row["path"], row["reason"]) for row in gaps],
                                 [(str(blocked), "scan_error")])
                previous = current
            self.assertTrue(build_index(self.options)["history"]["empty"])
            (self.root / "outside-change").write_bytes(b"real")
            build_index(self.options)
            self.assertEqual(self.page("metric=logical")["items"][0]["delta"], 4)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_parent_permissions_survive_child_access_loss_and_recovery(self):
        parent = self.root / "parent"
        blocked = parent / "blocked"
        blocked.mkdir(parents=True)
        (blocked / "sample").write_bytes(b"data")
        parent.chmod(0o700)
        build_index(self.options)
        original = filesystem.open_directory

        def restrict(path, *args):
            if path == str(blocked) and denied:
                raise PermissionError(errno.EACCES, "fixture")
            return original(path, *args)

        with patch.object(filesystem, "open_directory", restrict):
            for denied, mode in ((True, 0o711), (False, 0o700)):
                parent.chmod(mode)
                build_index(self.options)
                for metric in ("allocated", "logical"):
                    rows = self.page(f"metric={metric}")["items"]
                    self.assertEqual([(row["path"], row["status"], row["delta"]) for row in rows],
                                     [(str(parent), "modified", None)])
                    self.assertIsNone(rows[0][metric + "_before"])
                    self.assertIsNone(rows[0][metric + "_after"])
                self.assertEqual([row["path"] for row in self.page("view=coverage")["items"]], [str(blocked)])

    def test_disconnected_volume_and_scope_change(self):
        other = self.base / "other"
        other.mkdir()
        (other / "stored").write_bytes(b"file")
        options = ScanOptions(root=COMPUTER_ROOT, db=self.options.db)
        with patch.object(filesystem, "local_roots", return_value=[str(self.root), str(other)], create=True):
            build_index(options)
        with patch.object(filesystem, "local_roots", return_value=[str(self.root)], create=True):
            build_index(options)
        self.assertEqual(self.page("view=files")["items"], [])
        self.assertEqual(self.page("view=folders")["items"], [])
        coverage = self.page("view=coverage")["items"]
        self.assertEqual([(row["path"], row["reason"]) for row in coverage], [(str(other), "volume_changed")])
        build_index(self.options)
        self.assertEqual(self.page()["history"]["status"], "scope_changed")

    def test_changed_scan_options_start_a_new_baseline(self):
        for change in ({"exclude": ("skipped",)}, {"follow_bundles": True}, {"cross_devices": True}):
            with self.subTest(change=change):
                build_index(self.options)
                build_index(self.options)
                self.assertEqual(self.page()["history"]["status"], "ready")
                build_index(replace(self.options, **change))
                self.assertEqual(self.page()["history"]["status"], "scope_changed")

    def test_interrupted_comparison_preserves_the_published_index(self):
        old = build_index(self.options)
        (self.root / "new").touch()

        def progress(update):
            if update.phase == "comparison":
                raise InterruptedError("fixture")

        with self.assertRaises(InterruptedError):
            build_index(self.options, progress=progress)
        self.assertEqual(self.api.get_resource("/api/meta", ""), old)
        self.assertEqual(self.page()["history"]["status"], "baseline")

    def test_old_preserved_report_has_no_invented_start_time(self):
        build_index(self.options)
        (self.root / "new").touch()
        report = build_index(self.options)["history"]
        with closing(sqlite3.connect(self.options.db)) as db, db:
            old = {**report, "latest_empty_at": report["after"] + 30}
            db.execute("UPDATE meta SET value = ? WHERE key = 'history'", (json.dumps(old),))
        latest = self.page("view=files")
        self.assertIsNone(latest["history"]["before"])
        self.assertEqual(latest["items"], [])
        self.assertEqual(self.page("view=files&report=previous")["history"], report)

    def test_empty_scans_keep_the_last_nonempty_report_and_advance_the_baseline(self):
        build_index(self.options)
        (self.root / "new").touch()
        first = build_index(self.options)
        report = self.page("view=files")
        before = first["full_scanned_at"]
        for _ in range(2):
            latest = build_index(self.options)
            empty = self.page("view=files")
            self.assertEqual(empty["items"], [])
            self.assertTrue(empty["history"]["empty"])
            self.assertEqual(empty["history"]["before"], before)
            self.assertEqual(empty["history"]["after"], latest["full_scanned_at"])
            before = latest["full_scanned_at"]
            preserved = self.page("view=files&report=previous")
            self.assertEqual(preserved["items"], report["items"])
            self.assertEqual(preserved["history"]["after"], first["full_scanned_at"])
            self.assertEqual(preserved["history"], report["history"])
        (self.root / "another").touch()
        next_report = build_index(self.options)["history"]
        self.assertEqual(next_report["before"], latest["full_scanned_at"])
        self.assertNotIn("previous", next_report)
