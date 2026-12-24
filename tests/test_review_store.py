import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from treex.api.routes import TreexAPI
from treex.storage.index_reader import APIError
from treex.scanning.scan import ScanOptions, build_index, retry_index


class TreexReviewTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name).resolve()
        self.options = ScanOptions(root=self.root, db=self.root / "index.sqlite")
        self.api = TreexAPI(self.options.db)

    def test_reads_without_store_do_not_create_files(self):
        api = TreexAPI(self.root / "missing" / "index.sqlite")
        self.addCleanup(api.scans.close)
        self.assertEqual(api.get_resource("/api/review", "")["items"], [])
        self.assertIsNone(api.get_resource("/api/space", ""))
        self.assertEqual(api.get_resource("/api/snapshots", "grouped=1"), {"items": [], "paths": []})
        self.assertEqual(api.get_resource("/api/snapshots", "available=1"), {"available": False})
        self.assertFalse(api.review.path.parent.exists())

    def test_foreign_storage_is_never_initialized(self):
        for sql in (
            "CREATE TABLE unrelated (id INTEGER)",
            "CREATE TABLE review_items (id INTEGER)",
            """CREATE TABLE review_items (
                id INTEGER PRIMARY KEY, path BLOB NOT NULL, type TEXT NOT NULL,
                added_at REAL NOT NULL, size INTEGER, file_count INTEGER, fingerprint TEXT)""",
            None,
        ):
            with self.subTest(sql=sql):
                path = self.api.review.path
                path.unlink(missing_ok=True)
                with closing(sqlite3.connect(path)) as db:
                    if sql:
                        db.execute(sql)
                original = path.read_bytes()
                for route in ("/api/review", "/api/space", "/api/snapshots"):
                    with self.assertRaises(APIError) as error:
                        self.api.get_resource(route, "")
                    self.assertEqual(error.exception.status, 503)
                with self.assertRaises(APIError):
                    self.api.action("/api/review/remove", "id=1", None)
                self.assertEqual(path.read_bytes(), original)

    def test_legacy_read_uses_only_temporary_tables(self):
        path = self.api.review.path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE review_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT, path BLOB NOT NULL UNIQUE, type TEXT NOT NULL,
                added_at REAL NOT NULL, size INTEGER, file_count INTEGER, fingerprint TEXT)""")
            db.execute("INSERT INTO review_items VALUES (1, ?, 'dir', 1, 0, 1, 'null')", (str(self.root),))
        original = path.read_bytes()
        self.assertEqual(self.api.review.items(10, 0)[0]["path"], str(self.root))
        self.assertIsNone(self.api.review.measurement())
        self.assertEqual(self.api.scans.snapshots.catalog(), [])
        self.assertEqual(path.read_bytes(), original)
        self.api.review.remove(1)
        self.assertEqual(self.api.review.items(10, 0), [])

    def test_startup_waits_for_explicit_scan(self):
        self.assertFalse(self.options.db.exists())
        self.assertNotEqual(self.api.scans.status()["state"], "running")
        build_index(self.options)
        self.assertNotEqual(TreexAPI(self.options.db).scans.status()["state"], "running")

    def test_review_persists_detects_changes_and_ignores_its_own_storage(self):
        file = self.root / "selection"
        file.write_bytes(os.urandom(8192))
        meta = build_index(self.options)
        generation = str(meta["scanned_at"])
        item = self.api.get_resource("/api/search", "q=selection", generation)["items"][0]
        add = f"id={item['id']}"
        self.assertEqual(self.api.action("/api/review/add", add, generation), {"added": True})
        saved = self.api.get_resource("/api/review", "", generation)["items"][0]
        self.assertEqual(saved["state"], "unverified")
        self.assertEqual(saved["indexed_at"], meta["scanned_at"])
        self.assertEqual(self.api.action("/api/review/check", "", generation), {"checked": 1})
        self.assertEqual(self.api.get_resource("/api/review", "")["items"][0]["state"], "unchanged")
        file.write_bytes(os.urandom(32768))
        self.assertEqual(self.api.action("/api/review/add", add, generation), {"added": False})
        updated = build_index(self.options)
        self.assertEqual(updated["node_count"], meta["node_count"])
        other_process = TreexAPI(self.options.db)
        self.assertEqual(other_process.get_resource("/api/review", "")["items"][0]["state"], "unchanged")
        other_process.action("/api/review/check", "", None)
        changed = other_process.get_resource("/api/review", "")["items"][0]
        self.assertEqual((changed["id"], changed["size"], changed["state"]), (saved["id"], saved["size"], "changed"))
        with self.assertRaises(APIError):
            other_process.action("/api/review/add", add, generation)
        file.unlink()
        other_process.action("/api/review/check", "", None)
        missing = other_process.get_resource("/api/review", "")["items"][0]
        self.assertEqual(missing["state"], "missing")
        self.assertIsNone(missing["current_size"])
        self.assertEqual(missing["node"]["path"], str(file))  # Still present in the dated index.
        other_process.action("/api/review/remove", f"id={missing['id']}", None)
        self.assertEqual(self.api.get_resource("/api/review", "")["items"], [])

    def test_retry_dates_follow_only_rebuilt_nodes_and_recalculated_totals(self):
        branch = self.root / "branch"
        branch.mkdir()
        child = branch / "child"
        child.touch()
        sibling = self.root / "sibling"
        sibling.mkdir()
        initial = build_index(self.options)["scanned_at"]
        with self.api.index.connect() as db:
            ids = dict(db.execute("SELECT name, id FROM nodes"))
        self.api.add_review(f"id={ids['sibling']}", str(initial))
        retry = retry_index(self.options, ids["branch"], initial)[0]["scanned_at"]
        with self.api.index.connect() as db:
            ids = dict(db.execute("SELECT name, id FROM nodes"))
        for path in (self.root, child, branch):
            self.api.add_review(f"id={ids[path.name]}", str(retry))
        def dates():
            return {Path(row["path"]): (row["indexed_at"], row["node"]["indexed_at"])
                    for row in self.api.review_page("", None)["items"]}
        self.assertEqual(dates(), {sibling: (initial, initial), child: (retry, retry),
                                   branch: (retry, retry), self.root: (retry, retry)})
        later = retry_index(self.options, ids["sibling"], retry)[0]["scanned_at"]
        self.assertEqual(dates(), {sibling: (initial, later), child: (retry, retry),
                                   branch: (retry, retry), self.root: (retry, later)})

    def test_saved_folder_checks_and_snapshots_have_distinct_sources(self):
        folder = self.root / "folder"
        nested = folder / "nested"
        nested.mkdir(parents=True)
        file = nested / "data"
        file.write_bytes(os.urandom(8192))
        meta = build_index(self.options)
        version = str(meta["scanned_at"])
        node = self.api.get_resource("/api/overview", "", version)["directories"][0]

        def saved():
            return self.api.get_resource("/api/review", "", version)["items"][0]

        with patch("treex.storage.review_store.inspect_path", side_effect=AssertionError("unexpected path check")):
            self.api.action("/api/review/add", f"id={node['id']}", version)
            self.assertIsNone(saved()["checked_at"])
        file.write_bytes(os.urandom(65536))
        self.api.action("/api/review/check", "", version)
        check = saved()
        self.assertEqual(check["state"], "available")
        self.assertIsNotNone(check["checked_at"])
        self.assertIsNone(check["current_size"])
        self.assertEqual(check["indexed_size"], node["size_total"])
        self.api.start_scan("/api/snapshots/create", f"id={node['id']}", version)
        self.api.scans.worker.join(10)
        measured = saved()
        self.assertGreater(measured["snapshot_size"], check["indexed_size"])
        self.assertEqual(measured["checked_at"], check["checked_at"])
        self.assertEqual(measured["state"], "available")
        self.assertEqual(measured["snapshot_unavailable"], 0)

    def test_path_check_includes_unloaded_pages_and_is_persistent(self):
        for i in range(43):
            (self.root / str(i)).touch()
        meta = build_index(self.options)
        with self.api.index.connect() as db:
            ids = [row[0] for row in db.execute("SELECT id FROM nodes WHERE type='file'")]
        for node in ids:
            self.api.action("/api/review/add", f"id={node}", str(meta["scanned_at"]))
        self.assertEqual(self.api.action("/api/review/check", "", None)["checked"], 43)
        with patch("treex.storage.review_store.inspect_path", side_effect=AssertionError("unexpected path check")):
            review = TreexAPI(self.options.db).get_resource("/api/review", "offset=40")
            self.assertEqual([item["state"] for item in review["items"]], ["unchanged"] * 3)

    def test_review_can_capture_an_existing_path_from_history(self):
        file = self.root / "new"
        build_index(self.options)
        file.touch()
        meta = build_index(self.options)
        history = self.api.get_resource("/api/history", "view=files")["items"]
        row = next(item for item in history if item["path"] == str(file))
        result = self.api.action("/api/review/add", f"change={row['id']}", str(meta["scanned_at"]))
        self.assertTrue(result["added"])
        self.assertEqual(self.api.get_resource("/api/review", "")["items"][0]["path"], str(file))

    def test_generated_categories_and_count_sort(self):
        for path, count in (("app/node_modules", 3), ("app/dist", 1), ("app/.venv", 1),
                            ("random/dist", 2), ("random/env", 2), ("rust/target", 2)):
            folder = self.root / path
            folder.mkdir(parents=True)
            for number in range(count):
                (folder / f"data{number}").touch()
        (self.root / "app/package.json").touch()
        (self.root / "app/.venv/pyvenv.cfg").touch()
        (self.root / "rust/Cargo.toml").touch()
        build_index(self.options)
        rows = self.api.get_resource("/api/generated", "sort=files")["items"]
        self.assertEqual((rows[0]["name"], rows[0]["file_count"]), ("node_modules", 3))
        self.assertEqual({row["name"]: row["category"] for row in rows},
                         {"node_modules": "dependencies", ".venv": "environment", "dist": "build", "target": "build"})
        self.assertEqual({row["name"]: row["marker"] for row in rows},
                         {"node_modules": None, ".venv": "pyvenv.cfg", "dist": "package.json", "target": "Cargo.toml"})
        self.assertEqual([row["name"] for row in self.api.get_resource("/api/generated", "kind=environment")["items"]],
                         [".venv"])

    def test_measurement_retains_baseline_and_rejects_an_old_session(self):
        meta = build_index(self.options)
        generation = str(meta["scanned_at"])
        label = str(self.root)

        def sample(free, at):
            return {"at": at, "volumes": [
                {"path": label, "location": label, "device": "1", "total": 1000, "free": free},
            ]}

        before, later, earlier, fresh = sample(200, 1), sample(400, 3), sample(300, 2), sample(500, 4)
        with patch("treex.api.routes.sample_space", side_effect=[before, later, earlier, fresh]):
            first = self.api.action("/api/space/start", "", generation)
            check = "id=" + first["id"]
            compared = self.api.action("/api/space/check", check, generation)
            self.assertEqual((compared["before"], compared["after"]), (before, later))
            self.assertEqual(self.api.action("/api/space/check", check, generation), compared)
            new = self.api.action("/api/space/start", "", generation)
        self.assertEqual(new["before"], fresh)
        self.assertIsNone(new["after"])
        with self.assertRaises(APIError) as failure:
            self.api.action("/api/space/check", check, generation)
        self.assertEqual(failure.exception.code, "spaceChanged")
        self.assertEqual(TreexAPI(self.options.db).get_resource("/api/space", ""), new)
