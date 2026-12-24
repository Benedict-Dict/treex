import errno
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from treex.api.routes import TreexAPI
from treex.storage.index_reader import APIError
from treex.platforms import filesystem
from treex.scanning.scan import ScanOptions, build_index


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name).resolve()
        self.db = self.root / "index.sqlite"
        self.folder = self.root / "Work"
        self.folder.mkdir()
        self.file = self.folder / "draft"
        self.file.write_bytes(b"abc")
        self.meta = build_index(ScanOptions(root=self.root, db=self.db))
        self.api = TreexAPI(self.db)
        self.addCleanup(self.api.scans.close)
        self.version = str(self.meta["scanned_at"])
        with self.api.index.connect() as db:
            self.ids = dict(db.execute("SELECT name, id FROM nodes"))

    def take(self, **params):
        self.api.start_scan("/api/snapshots/create", urlencode(params), self.version)
        self.api.scans.worker.join(10)
        state = self.api.scans.status()
        self.assertEqual(state["state"], "succeeded", state)
        return state["snapshot_id"]

    def compare(self, a, b, **params):
        return self.api.get_resource("/api/snapshots/compare", urlencode(dict(before=a, after=b, **params)))

    def test_cancel_snapshot_rolls_back_entries_and_preserves_saved_pair(self):
        folder = self.ids["Work"]
        first = self.take(id=folder)
        second = self.take(id=folder)
        publish = self.api.scans.begin_publish

        def stop():
            self.api.scans.cancel(self.api.scans.status()["job"])
            publish()

        with patch.object(self.api.scans, "begin_publish", stop):
            self.api.start_scan("/api/snapshots/create", "id=" + str(folder), self.version)
            self.api.scans.worker.join(5)
        self.assertEqual(self.api.scans.status()["state"], "cancelled")
        with self.api.review.connect() as db:
            for table, key in [("snapshots", "id"), ("snapshot_entries", "snapshot_id"),
                               ("snapshot_output", "snapshot_id")]:
                self.assertEqual({row[0] for row in db.execute(f"SELECT DISTINCT {key} FROM {table}")}, {first, second})
        self.assertGreater(self.take(id=folder), second)

    def test_explicit_folder_history_and_persistence(self):
        first = self.take(id=self.meta["root_id"], title="Début")
        self.file.write_bytes(b"abcdef")
        second = self.take(snapshot=first)
        last = self.take(snapshot=first)
        self.assertEqual(self.api.get_resource("/api/meta", "")["scanned_at"], self.meta["scanned_at"])
        fresh = TreexAPI(self.db)
        items = fresh.get_resource("/api/snapshots", "")["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual(items[-1]["title"], "Début")
        self.assertEqual(items[0]["logical"], 6)
        self.assertEqual(items[0]["files"], 1)
        self.assertEqual(items[0]["folders"], 1)
        self.assertEqual(self.compare(second, last, view="files")["items"], [])
        self.assertEqual(self.compare(second, last, view="folders")["items"], [])
        folders = self.compare(first, last, view="folders", metric="logical")["items"]
        folder = next(item for item in folders if item["path"] == str(self.folder))
        page = self.compare(first, last, view="files", metric="logical", folder=folder["id"], status="grown")
        self.assertEqual(page["items"][0]["delta"], 3)
        self.assertEqual(page["items"][0]["path"], str(self.file))

    def test_reject_stale_generation_files_and_mixed_roots(self):
        with self.assertRaises(APIError):
            self.api.start_scan("/api/snapshots/create", "id=1", "1")
        with self.assertRaises(APIError):
            self.take(id=self.ids["draft"])
        a = self.take(id=self.meta["root_id"])
        b = self.take(id=self.ids["Work"])
        for pair in ((a, b), (a, a), (b, a), (a, 500)):
            with self.assertRaises(APIError):
                self.compare(*pair)

    def test_snapshots_with_different_exclusions_are_not_compared(self):
        first = self.take(id=self.ids["Work"])
        self.meta = build_index(ScanOptions(root=self.root, db=self.db, exclude=("Work/draft",)))
        self.version = str(self.meta["scanned_at"])
        with self.api.index.connect() as db:
            folder = db.execute("SELECT id FROM nodes WHERE name = 'Work'").fetchone()[0]
        second = self.take(id=folder)
        with self.assertRaises(APIError):
            self.compare(first, second)
        series = self.api.get_resource("/api/snapshots", "snapshot=" + str(second))
        self.assertEqual([item["id"] for item in series["items"]], [second])

    def test_read_and_compare_without_main_index(self):
        self.assertFalse(self.api.get_resource("/api/snapshots", "available=1")["available"])
        self.assertFalse(self.api.review.path.exists())
        a = self.take(id=self.ids["Work"])
        self.file.write_bytes(b"abcdef")
        b = self.take(snapshot=a)
        self.db.rename(self.db.with_suffix(".offline"))
        with patch.object(filesystem, "metadata", side_effect=AssertionError):
            self.assertTrue(self.api.get_resource("/api/snapshots", "available=1")["available"])
            self.assertEqual(len(self.api.get_resource("/api/snapshots", "")["items"]), 2)
            self.assertEqual(self.compare(a, b, view="files", metric="logical")["items"][0]["delta"], 3)
        self.assertFalse(self.db.exists())

    def test_load_only_the_requested_compatible_series_even_without_index(self):
        a = self.take(id=self.ids["Work"])
        b = self.take(id=self.meta["root_id"])
        c = self.take(snapshot=a)
        d = self.take(snapshot=b)
        with self.api.review.connect() as db:
            db.execute("UPDATE snapshots SET exclusions='other' WHERE id=?", (a,))
        self.db.rename(self.db.with_suffix(".offline"))
        def read(params):
            return self.api.get_resource("/api/snapshots", params)

        with patch.object(filesystem, "metadata", side_effect=AssertionError):
            all_rows = read("")["items"]
            with patch.object(self.api.scans.snapshots, "catalog", side_effect=AssertionError):
                latest = read("grouped=1")
                self.assertEqual([row["series"] for row in latest["paths"]], [b, c, a])
                self.assertEqual(latest["items"], [row for row in all_rows if row["series"] == b])
                self.assertEqual(read(f"snapshot={d}"), {"items": latest["items"]})
                self.assertEqual(read(f"grouped=1&snapshot={c}")["items"], [all_rows[1]])
                self.assertEqual(read(f"snapshot={a}")["items"], [all_rows[-1]])
                self.assertEqual(read("snapshot=1000"), {"items": []})
                with self.assertRaises(APIError):
                    read("snapshot=0")

    def test_legacy_snapshots_without_recorded_output_path(self):
        first = self.take(id=self.meta["root_id"])
        second = self.take(snapshot=first)
        with self.api.review.connect() as db:
            db.execute("DROP TABLE snapshot_output")
        self.assertEqual(self.compare(first, second, view="folders")["items"], [])
        third = self.take(snapshot=second)
        self.assertEqual(self.compare(second, third, view="folders")["items"], [])

    def test_snapshot_directory_mtime_only(self):
        first = self.take(id=self.ids["Work"])
        os.utime(self.folder, (1000, 1000))
        second = self.take(snapshot=first)
        rows = self.compare(first, second, view="folders")["items"]
        self.assertEqual([(row["status"], row["delta"]) for row in rows], [("modified", 0)])

    @unittest.skipIf(os.name == "nt", "POSIX symlinks")
    def test_snapshot_store_through_alias_ignores_only_its_own_mtime(self):
        alias = self.root / "alias"
        alias.symlink_to(self.folder, target_is_directory=True)
        root = alias / "sample"
        root.mkdir()
        storage = self.folder / "sample" / "data"
        storage.mkdir(mode=0o700)
        db = storage / "index.sqlite"
        meta = build_index(ScanOptions(root=root, db=db))
        self.api = TreexAPI(db)
        self.addCleanup(self.api.scans.close)
        self.version = str(meta["scanned_at"])
        first = self.take(id=meta["root_id"])
        second = self.take(snapshot=first)
        storage.chmod(0o711)
        os.utime(root, (1000, 1000))
        third = self.take(snapshot=second)
        alias.unlink()
        db.rename(db.with_suffix(".offline"))
        with patch.object(filesystem, "metadata", side_effect=AssertionError("unexpected live lookup")):
            self.assertEqual(self.compare(first, second, view="folders")["items"], [])
            rows = self.compare(second, third, view="folders")["items"]
            self.assertEqual({row["path"] for row in rows}, {str(root), str(root / "data")})
            self.assertTrue(all(row["status"] == "modified" for row in rows))

    @unittest.skipIf(os.name == "nt", "POSIX symlinks")
    def test_snapshot_with_linked_database_parent_excludes_storage_files(self):
        alias = self.root / "storage"
        alias.symlink_to(self.folder, target_is_directory=True)
        db = alias / "index.sqlite"
        meta = build_index(ScanOptions(root=self.folder, db=db))
        self.api = TreexAPI(db)
        self.addCleanup(self.api.scans.close)
        self.version = str(meta["scanned_at"])
        first = self.take(id=meta["root_id"])
        second = self.take(snapshot=first)
        self.assertEqual([(row["files"], row["logical"]) for row in self.api.scans.snapshots.catalog()],
                         [(1, 3), (1, 3)])
        self.assertEqual(self.compare(first, second, view="folders")["items"], [])
        self.assertEqual(self.compare(first, second, view="files")["items"], [])

    @unittest.skipIf(os.name == "nt", "POSIX symlinks")
    def test_snapshot_through_indexed_parent_link_rejects_redirection(self):
        alias = self.root / "alias"
        alias.symlink_to(self.folder, target_is_directory=True)
        root = alias / "nested"
        root.mkdir()
        (root / "data").write_bytes(b"abc")
        (root / "excluded").write_bytes(b"ignored")
        meta = build_index(ScanOptions(root=root, db=self.db, exclude=("excluded",)))
        self.version = str(meta["scanned_at"])
        first = self.take(id=meta["root_id"])
        self.assertEqual(self.api.scans.snapshots.catalog()[0]["logical"], 3)
        other = self.root / "other"
        (other / "nested").mkdir(parents=True)
        alias.unlink()
        alias.symlink_to(other, target_is_directory=True)
        self.api.start_scan("/api/snapshots/create", f"snapshot={first}", self.version)
        self.api.scans.worker.join(10)
        self.assertEqual(self.api.scans.status()["state"], "failed")
        self.assertEqual(len(self.api.scans.snapshots.catalog()), 1)

    def test_snapshot_accepts_pathlike_root(self):
        result = self.api.scans.snapshots.capture(
            ScanOptions(root=self.folder, db=self.db), "Work", progress=None, cancelled=lambda: False
        )
        item = self.api.scans.snapshots.catalog()[0]
        self.assertEqual(item["id"], result["snapshot_id"])
        self.assertEqual(item["path"], str(self.folder))
        self.assertEqual(item["files"], 1)

    def test_snapshot_deduplicates_hard_links_without_retry_data(self):
        os.link(self.file, self.folder / "alias")
        self.take(id=self.ids["Work"])
        item = self.api.get_resource("/api/snapshots", "")["items"][0]
        self.assertEqual(item["files"], 2)
        self.assertEqual(item["logical"], 2 * self.file.stat().st_size)
        self.assertEqual(item["allocated"], filesystem.allocated_size(filesystem.metadata(str(self.file))))

    def test_unreadable_snapshot_root_preserves_previous_snapshot(self):
        first = self.take(id=self.ids["Work"])
        with patch.object(filesystem, "open_directory", side_effect=PermissionError(errno.EACCES, "denied")):
            self.api.start_scan("/api/snapshots/create", f"snapshot={first}", self.version)
            self.api.scans.worker.join(10)
        state = self.api.scans.status()
        self.assertEqual(state["state"], "failed", state)
        self.assertNotIn("snapshot_id", state)
        self.assertEqual([row["id"] for row in self.api.scans.snapshots.catalog()], [first])

    def test_coverage_loss_is_not_disappearance(self):
        first = self.take(id=self.meta["root_id"])
        original = filesystem.open_directory

        def denied(path, *args):
            if path == str(self.folder):
                raise PermissionError(errno.EACCES, "denied")
            return original(path, *args)

        with patch.object(filesystem, "open_directory", denied):
            second = self.take(snapshot=first)
        self.assertEqual(self.api.get_resource("/api/snapshots", "")["items"][0]["unavailable"], 1)
        self.assertEqual(self.compare(first, second, view="files")["items"], [])
        self.assertEqual(self.compare(first, second, view="coverage")["items"][0]["path"], str(self.folder))

    def test_partial_snapshots_preserve_parent_metadata_without_hard_link_delta(self):
        blocked = self.folder / "partial"
        blocked.mkdir()
        os.link(self.file, blocked / "shared")
        (blocked / "private").write_bytes(self.file.read_bytes())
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
            first = self.take(id=self.ids["Work"])
            os.utime(self.folder, (1000, 1000))
            visible = "private"
            second = self.take(snapshot=first)
        rows = self.compare(first, second, view="folders")["items"]
        self.assertEqual([(row["path"], row["status"], row["delta"]) for row in rows],
                         [(str(self.folder), "modified", None)])
        self.assertEqual(rows[0]["modified_after"], 1000)
        self.assertEqual(self.compare(first, second, view="files")["items"], [])
        gaps = self.compare(first, second, view="coverage")["items"]
        self.assertEqual([row["path"] for row in gaps], [str(blocked)])

    def test_moves_and_pagination(self):
        first = self.take(id=self.ids["Work"])
        moved = self.folder / "renamed"
        self.file.rename(moved)
        (self.folder / "new").write_bytes(os.urandom(2048))
        second = self.take(snapshot=first)
        page = self.compare(first, second, view="files", limit=1)
        self.assertEqual(page["next_offset"], 1)
        rows = self.compare(first, second, view="files")["items"]
        if getattr(filesystem.metadata(str(moved)), "st_birthtime", None) is not None:
            self.assertEqual(next(row["old_path"] for row in rows if row["status"] == "moved"), str(self.file))

    def test_existing_review_database_is_preserved(self):
        with closing(sqlite3.connect(self.api.review.path)) as db, db:
            db.execute("""CREATE TABLE review_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT, path BLOB NOT NULL UNIQUE, type TEXT NOT NULL,
                added_at REAL NOT NULL, size INTEGER, file_count INTEGER, fingerprint TEXT)""")
            db.execute("INSERT INTO review_items VALUES (1, ?, 'dir', 1, 0, 1, 'null')", (str(self.folder),))
        key = self.take(id=self.ids["Work"])
        item = self.api.get_resource("/api/review", "", self.version)["items"][0]
        self.assertEqual(item["path"], str(self.folder))
        self.assertEqual(item["snapshot"], key)
        self.assertEqual(item["added_at"], 1)

    @unittest.skipIf(os.name == "nt", "POSIX symlinks")
    def test_replaced_folder_cannot_redirect_a_snapshot(self):
        self.folder.rename(self.root / "other")
        self.folder.symlink_to(self.root / "other", target_is_directory=True)
        self.api.start_scan("/api/snapshots/create", "id=" + str(self.ids["Work"]), self.version)
        self.api.scans.worker.join(10)
        self.assertEqual(self.api.scans.status()["state"], "failed")
        self.assertEqual(self.api.get_resource("/api/snapshots", "")["items"], [])
