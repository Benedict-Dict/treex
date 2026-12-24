import errno
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
from contextlib import closing
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

from treex.api.routes import TreexAPI
from treex.api.scan_jobs import ScanJob
from treex.storage.index_reader import APIError, Index
from treex.platforms import filesystem
from treex.scanning.scan import COMPUTER_ROOT, ScanOptions, build_index


class IndexTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory(prefix="treex-server-test-")
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name) / "root"
        self.folder = self.root / "Docs"
        self.folder.mkdir(parents=True)
        self.options = ScanOptions(root=self.root, db=Path(storage.name) / "index.sqlite")
        self.index = Index(self.options.db)

    def test_first_run_scope_is_configuration_only(self):
        for root in (self.root, COMPUTER_ROOT, None):
            with self.subTest(root=root):
                api = TreexAPI(self.options.db, root)
                self.addCleanup(api.scans.close)
                with patch.object(api.scans, "options", side_effect=AssertionError), patch("treex.api.scan_jobs.build_index") as build:
                    status = api.get_resource("/api/scan/status", "")
                self.assertEqual(status["configured_root"], os.fspath(root) if root is not None else None)
                self.assertEqual(status["state"], "idle")
                build.assert_not_called()
                self.assertFalse(self.options.db.exists())

    def test_first_publication_keeps_competing_index(self):
        winner = []

        def publish_other():
            (self.folder / "winner.txt").touch()
            build_index(self.options)
            winner.append(self.options.db.read_bytes())

        with self.assertRaisesRegex(ValueError, "The index changed"):
            build_index(self.options, begin_publish=publish_other)
        self.assertEqual(self.options.db.read_bytes(), winner[0])

    def test_cancel_before_publication_preserves_index_and_cannot_cancel_next_job(self):
        initial = build_index(self.options)
        (self.folder / "note").touch()
        api = TreexAPI(self.options.db, self.root)
        self.addCleanup(api.scans.close)
        publish = api.scans.begin_publish
        reached, release = threading.Event(), threading.Event()

        def pause():
            reached.set()
            if not release.wait(5):
                raise TimeoutError()

        def before_publish():
            pause()
            publish()

        def after_publish_started():
            publish()
            pause()

        with patch.object(api.scans, "begin_publish", before_publish):
            first = api.start_scan("/api/scan", "")
            try:
                self.assertTrue(reached.wait(5))
                query = "job=" + first["job"]
                for _ in range(2):
                    self.assertTrue(api.action("/api/scan/cancel", query, None)["cancelling"])
                with self.assertRaises(APIError):
                    api.start_scan("/api/scan", "")
            finally:
                release.set()
                api.scans.worker.join(5)
        self.assertEqual(api.scans.status()["state"], "cancelled")
        self.assertEqual(api.get_resource("/api/meta", "")["scanned_at"], initial["scanned_at"])

        reached.clear()
        release.clear()
        with patch.object(api.scans, "begin_publish", after_publish_started):
            second = api.start_scan("/api/scan", "")
            try:
                self.assertTrue(reached.wait(5))
                with self.assertRaises(APIError) as changed:
                    api.action("/api/scan/cancel", query, None)
                self.assertEqual(changed.exception.code, "scan_changed")
                late = api.action("/api/scan/cancel", "job=" + second["job"], None)
                self.assertTrue(late["publishing"])
                self.assertNotIn("cancelling", late)
            finally:
                release.set()
                api.scans.worker.join(5)
        self.assertEqual(api.scans.status()["state"], "succeeded")
        self.assertEqual(api.get_resource("/api/meta", "")["file_count"], 1)

    def test_cancel_first_scan_leaves_no_index(self):
        api = TreexAPI(self.options.db, self.root)
        self.addCleanup(api.scans.close)
        progress = api.scans.update_progress

        def stop(value):
            api.scans.cancel(api.scans.status()["job"])
            progress(value)

        with patch.object(api.scans, "update_progress", stop):
            api.start_scan("/api/scan", "")
            api.scans.worker.join(5)
        self.assertEqual(api.scans.status()["state"], "cancelled")
        self.assertFalse(self.options.db.exists())

    def test_stale_generation_is_rejected_after_atomic_replacement(self):
        old = build_index(self.options)
        (self.folder / "note").touch()
        if os.name == "nt":
            job = ScanJob(self.index, self.root)
            self.addCleanup(job.close)
            with self.index.connect(str(old["scanned_at"])) as old_db:
                job.start()
                self.assertEqual(Index.meta(old_db), old)
            job.worker.join(timeout=10)
            self.assertEqual(job.status()["state"], "succeeded", job.status()["error"])
        else:
            with self.index.connect(str(old["scanned_at"])) as old_db:
                build_index(self.options)
                self.assertEqual(Index.meta(old_db), old)
        with self.assertRaises(APIError) as caught:
            with self.index.connect(str(old["scanned_at"])):
                self.fail("Old generation opened the new index")
        self.assertEqual(caught.exception.code, "index_changed")
        self.assertEqual(caught.exception.status, 409)
        with self.index.connect() as db:
            self.assertEqual(Index.meta(db)["file_count"], 1)

    def test_restore_path_to_folder_or_nearest_indexed_ancestor(self):
        child = self.folder / "Tax docs"
        child.mkdir()
        build_index(self.options)
        with self.index.connect() as db:
            route = Index.path_at(db, str(child))
            self.assertEqual([node["name"] for node in route], ["root", "Docs", "Tax docs"])
        child.rmdir()
        build_index(self.options)
        with self.index.connect() as db:
            self.assertEqual(Index.path_at(db, str(child))[-1]["path"], str(self.folder))

    def test_node_includes_exact_bytes_beyond_javascript_integer_precision(self):
        meta = build_index(self.options)
        allocated, logical = 2**53 + 3, 2**53 + 1
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET size_total = ?, apparent_total = ? WHERE id = ?",
                       (allocated, logical, meta["root_id"]))
        with self.index.connect() as db:
            node = Index.node(db, meta["root_id"])
        self.assertEqual(node["size_total_exact"], str(allocated))
        self.assertEqual(node["apparent_total_exact"], str(logical))

    def test_cancel_retry_keeps_denied_branch_and_original_generation(self):
        open_directory = filesystem.open_directory

        def denied(path, *args):
            if path == str(self.folder):
                raise PermissionError(errno.EACCES, "Denied")
            return open_directory(path, *args)

        with patch.object(filesystem, "open_directory", side_effect=denied):
            initial = build_index(self.options)
        with self.index.connect() as db:
            node_id = db.execute("SELECT id FROM nodes WHERE path = ?", (str(self.folder),)).fetchone()[0]
        job = ScanJob(self.index, None)
        self.addCleanup(job.close)
        publish = job.begin_publish

        def stop():
            job.cancel(job.status()["job"])
            publish()

        with patch.object(job, "begin_publish", stop):
            job.start(retry_id=node_id, generation=str(initial["scanned_at"]))
            job.worker.join(5)
        self.assertEqual(job.status()["state"], "cancelled")
        with self.index.connect(str(initial["scanned_at"])) as db:
            self.assertEqual(Index.meta(db)["access_error_count"], 1)

    def test_retry_resizes_shared_inode_once_per_ancestor_and_once_per_logical_path(self):
        denied = self.folder / "blocked"
        denied.mkdir()
        other = self.root / "other"
        other.mkdir()
        source = other / "source"
        source.touch()
        os.link(source, other / "second")
        os.link(source, denied / "inside")
        aliases = 3
        if sys.platform == "darwin":
            package = other / "Hidden.app"
            package.mkdir()
            os.link(source, package / "one")
            os.link(source, package / "two")
            aliases += 2
        original = filesystem.open_directory

        def restrict(path, *args):
            if path == str(denied):
                raise PermissionError(errno.EACCES, "denied")
            return original(path, *args)

        job = ScanJob(self.index, None)
        self.addCleanup(job.close)
        for length in (65536, 65535, 0):
            with self.subTest(length=length):
                with patch.object(filesystem, "open_directory", restrict):
                    initial = build_index(self.options)
                with self.index.connect() as db:
                    node_id = Index.find_path(db, str(denied))["id"]
                source.write_bytes(os.urandom(length))
                with patch.object(filesystem, "open_directory", wraps=original) as opened:
                    job.start(retry_id=node_id, generation=str(initial["scanned_at"]))
                    job.worker.join(10)
                self.assertEqual(job.status()["state"], "succeeded", job.status())
                self.assertNotIn(str(other), [call.args[0] for call in opened.call_args_list])

                def totals():
                    with self.index.connect() as db:
                        return [tuple(row) for row in db.execute("""
                            SELECT path, size_own, size_total, apparent_size, apparent_total, file_count
                            FROM nodes ORDER BY path
                        """)]

                retried = totals()
                with self.index.connect() as db:
                    current = Index.meta(db)
                    self.assertEqual(current["full_scanned_at"], initial["scanned_at"])
                    self.assertEqual(current["apparent_total"], aliases * length)
                    self.assertEqual(current["size_total"], filesystem.allocated_size(filesystem.metadata(str(source))))
                    self.assertEqual(db.execute("SELECT COUNT(DISTINCT size) FROM entry_identities WHERE kind='file'").fetchone()[0], 1)
                full = build_index(self.options)
                self.assertEqual(retried, totals())
                self.assertEqual(full["apparent_total"], aliases * length)

    @unittest.skipUnless(sys.platform == "darwin", "macOS package scanning")
    @unittest.skipUnless(sys.platform == "darwin", "macOS packages")
    def test_retry_follows_a_file_linked_from_a_package_after_the_scan(self):
        shared = []
        for name in ("One.app", "Two.app"):
            package = self.root / name
            package.mkdir()
            (package / "untouched").write_bytes(b"0" * 300)
            shared.append(package / "shared")
            shared[-1].write_bytes(b"1" * 100)
        initial = build_index(self.options)
        for number, path in enumerate(shared):
            os.link(path, self.folder / str(number))
            path.write_bytes(b"2" * 50000)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET error = 'Permission denied (errno 13)' WHERE name = 'Docs'")
            folder = db.execute("SELECT id FROM nodes WHERE name = 'Docs'").fetchone()[0]
        job = ScanJob(self.index, None)
        self.addCleanup(job.close)
        job.start(retry_id=folder, generation=str(initial["scanned_at"]))
        job.worker.join(10)
        self.assertEqual(job.status()["state"], "succeeded", job.status())

        def totals():
            with self.index.connect() as db:
                meta = Index.meta(db)
                return [meta[key] for key in ("node_count", "visited_count", "size_total", "apparent_total", "file_count")], [
                    tuple(row) for row in db.execute(
                        "SELECT path, size_own, size_total, apparent_total, file_count FROM nodes ORDER BY path")]

        retried = totals()
        build_index(self.options)
        self.assertEqual(retried, totals())

    @unittest.skipUnless(sys.platform == "darwin", "Only macOS keeps the scope of an existing index")
    def test_macos_refresh_preserves_scope_only_for_the_same_root(self):
        package = self.folder / "Demo.app"
        package.mkdir()
        (package / "inside").touch()
        (self.folder / "excluded").touch()
        initial = build_index(ScanOptions(root=self.root, db=self.options.db, follow_bundles=True,
                                          cross_devices=True, include_volumes=True, exclude=("Docs/excluded",)))
        job = ScanJob(self.index, self.root)
        self.addCleanup(job.close)
        job.start()
        job.worker.join(10)
        self.assertEqual(job.status()["state"], "succeeded", job.status())
        with self.index.connect() as db:
            meta = Index.meta(db)
            for key in ("follow_bundles", "cross_devices", "include_volumes", "exclude"):
                self.assertEqual(meta[key], initial[key])
            self.assertEqual(meta["history"]["status"], "ready")
            self.assertIsNotNone(Index.find_path(db, str(package / "inside")))
            self.assertIsNone(Index.find_path(db, str(self.folder / "excluded")))
        self.assertEqual(ScanJob(self.index, self.root, exclude=("runtime",)).options().exclude,
                         ("Docs/excluded", "runtime"))
        self.assertEqual(ScanJob(self.index, self.folder).options(), ScanOptions(root=self.folder, db=self.index.path))

    def test_retry_replaces_only_denied_branch_and_deduplicates_ancestor_totals(self):
        denied = self.folder / "Desktop"
        denied.mkdir()
        elsewhere = self.root / "existing"
        elsewhere.write_bytes(b"x" * 8192)
        other_error = self.folder / "gone"
        other_error.mkdir()
        open_directory = filesystem.open_directory

        def initial_access(path, *args):
            if path == str(denied):
                raise PermissionError(errno.EACCES, "Denied")
            if path == str(other_error):
                raise FileNotFoundError(errno.ENOENT, "Gone")
            return open_directory(path, *args)

        with patch.object(filesystem, "open_directory", side_effect=initial_access):
            initial = build_index(self.options)
        with self.index.connect() as db:
            node_id, non_permission_id = (
                db.execute("SELECT id FROM nodes WHERE path = ?", (str(path),)).fetchone()[0]
                for path in (denied, other_error)
            )

        job = ScanJob(self.index, None)
        self.addCleanup(job.close)
        generation = str(initial["scanned_at"])
        with self.assertRaises(APIError) as caught:
            job.start(retry_id=non_permission_id, generation=generation)
        self.assertEqual(caught.exception.code, "retry_unavailable")

        with patch.object(filesystem, "open_directory", side_effect=initial_access):
            job.start(retry_id=node_id, generation=generation)
            job.worker.join(timeout=10)
        self.assertEqual(job.status().get("message"), "retry_denied", job.status())
        with self.index.connect() as db:
            retry_meta = Index.meta(db)
            node_id = db.execute("SELECT id FROM nodes WHERE path = ?", (str(denied),)).fetchone()[0]
        self.assertEqual(retry_meta["error_count"], 2)

        os.link(elsewhere, denied / "shared")
        private = denied / "private"
        private.write_bytes(b"abc")
        sibling = self.folder / "unrelated"
        sibling.mkdir()
        (sibling / "latest").write_bytes(b"fresh")
        with patch.object(filesystem, "open_directory", wraps=open_directory) as opened:
            job.start(retry_id=node_id, generation=str(retry_meta["scanned_at"]))
            job.worker.join(timeout=10)
        self.assertEqual(job.status().get("message"), "retry_done", job.status())
        self.assertEqual([call.args[0] for call in opened.call_args_list],
                         [str(self.root), str(self.folder), str(denied)])
        shared_allocation = filesystem.allocated_size(filesystem.metadata(str(elsewhere)))
        private_allocation = filesystem.allocated_size(filesystem.metadata(str(private)))
        with self.index.connect() as db:
            meta = Index.meta(db)
            rows = {row["path"]: row for row in db.execute("SELECT * FROM nodes")}
        self.assertEqual(meta["size_total"], shared_allocation + private_allocation)
        self.assertEqual(meta["apparent_total"], 2 * 8192 + 3)
        self.assertEqual(meta["file_count"], 3)
        self.assertEqual(meta["error_count"], 1)
        self.assertEqual(meta["access_error_count"], 0)
        self.assertEqual(meta["full_scanned_at"], initial["scanned_at"])
        self.assertNotEqual(meta["scanned_at"], meta["full_scanned_at"])
        self.assertEqual(rows[str(self.folder)]["size_total"], shared_allocation + private_allocation)
        self.assertEqual(rows[str(denied)]["size_total"], shared_allocation + private_allocation)
        self.assertIsNone(rows[str(denied)]["error"])
        self.assertNotIn(str(sibling), rows)
        self.assertEqual(rows[str(other_error)]["id"], non_permission_id)

    def test_restore_windows_drive_and_unc_paths(self):
        build_index(self.options)
        for root in (PureWindowsPath("C:/"), PureWindowsPath("//server/share/")):
            with self.subTest(root=root):
                folder = root / self.folder.name
                with closing(sqlite3.connect(self.options.db)) as db, db:
                    db.execute("UPDATE nodes SET path = ? WHERE parent_id IS NULL", (str(root),))
                    db.execute("UPDATE nodes SET path = ? WHERE name = ?", (str(folder), self.folder.name))
                with self.index.connect() as db:
                    route = Index.path_at(db, str(folder / "Renamed folder"))
                    self.assertEqual([node["path"] for node in route], [str(root), str(folder)])

    def test_computer_index_keeps_volumes_separate_and_can_retry_inside_one(self):
        second = self.root / "Second"
        second.mkdir()
        denied = second / "Desktop"
        denied.mkdir()
        (self.folder / "first.txt").write_bytes(b"first")
        (denied / "second.txt").write_bytes(b"second")
        open_directory = filesystem.open_directory

        def blocked(path, *args):
            if path == str(denied):
                raise PermissionError(errno.EACCES, "Denied")
            return open_directory(path, *args)

        options = ScanOptions(root=COMPUTER_ROOT, db=self.options.db)
        with patch.object(filesystem, "local_roots", create=True, return_value=[str(self.folder), str(second)]):
            with patch.object(filesystem, "open_directory", side_effect=blocked):
                initial = build_index(options)
        computer_id = initial["root_id"]
        with self.index.connect() as db:
            nodes = db.execute("SELECT name FROM nodes WHERE parent_id = ? ORDER BY id", (computer_id,)).fetchall()
            self.assertEqual([n["name"] for n in nodes], ["Docs", "Second"])
            node_id = db.execute("SELECT id FROM nodes WHERE path = ?", (str(denied),)).fetchone()[0]
            self.assertEqual(Index.path_at(db, COMPUTER_ROOT)[0]["id"], computer_id)
        self.assertEqual(initial["apparent_total"], 5)
        job = ScanJob(self.index, None)
        self.addCleanup(job.close)
        job.start(retry_id=node_id, generation=str(initial["scanned_at"]))
        job.worker.join(timeout=10)
        self.assertEqual(job.status().get("message"), "retry_done", job.status())
        with self.index.connect() as db:
            final = Index.meta(db)
        self.assertEqual(final["apparent_total"], 11)
        self.assertEqual(final["error_count"], 0)
        self.assertEqual(final["root_id"], computer_id)

        with closing(sqlite3.connect(self.options.db)) as db, db:
            for place, path in ((self.folder, "C:\\"), (second, "D:\\"), (denied, "D:\\Desktop")):
                db.execute("UPDATE nodes SET path = ? WHERE path = ?", (path, str(place)))
        with self.index.connect() as db:
            route = Index.path_at(db, "D:\\Desktop")
            self.assertEqual([node["path"] for node in route], [COMPUTER_ROOT, "D:\\", "D:\\Desktop"])

    @unittest.skipIf(os.name == "nt", "checks POSIX file names as bytes")
    def test_restore_path_preserves_undecodable_bytes(self):
        build_index(self.options)
        raw_name = b"raw-\xff"
        raw_path = os.fsencode(self.folder) + b"/" + raw_name
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute(
                """INSERT INTO nodes (parent_id, name, path, type)
                SELECT id, ?, ?, 'dir' FROM nodes WHERE path = ?""",
                (raw_name, raw_path, str(self.folder)),
            )
        with self.index.connect() as db:
            route = Index.path_at(db, os.fsdecode(raw_path))
            self.assertEqual(route[-1]["name"], "raw-\\xff")
            self.assertEqual(route[-1]["path_bytes"], raw_path.hex())

    def test_overview_does_not_measure_space_even_with_legacy_index(self):
        meta = build_index(self.options)
        api = TreexAPI(self.options.db)
        with patch("treex.storage.review_store.shutil.disk_usage", side_effect=AssertionError("live volume check")):
            self.assertEqual(api.get_resource("/api/overview", "")["space_at"], meta["space_sample"]["at"])
            with closing(sqlite3.connect(self.options.db)) as db, db:
                db.execute("DELETE FROM meta WHERE key = 'space_sample'")
            old = api.get_resource("/api/overview", "")
            self.assertIsNone(old["space_at"])
            self.assertIsNone(old["volumes"][0]["free"])
        sample = api.action("/api/space/start", "", str(meta["scanned_at"]))
        self.assertEqual(api.get_resource("/api/overview", "")["space_at"], sample["before"]["at"])

    def overview_coverage(self, root, volumes, *, measured=None, **changes):
        """Return the overview of an index whose stored metadata describes whole volumes."""
        meta = build_index(self.options)
        sample = {"at": meta["scanned_at"], "volumes": [
            {"path": path, "location": path, "device": "1", "total": 2000, "free": 900, **used}
            for path, used in volumes
        ]}
        values = {"root": root, "space_sample": sample, "scan_mounts": [[path, "1"] for path, _ in volumes],
                  "size_total": 700, **changes}
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("DELETE FROM nodes WHERE parent_id IS NOT NULL")
            db.execute("UPDATE nodes SET path = ?, size_total = 700", (root,))
            if root == COMPUTER_ROOT:
                db.executemany("INSERT INTO nodes (parent_id, name, path, type) SELECT id, ?, ?, 'dir' "
                               "FROM nodes WHERE parent_id IS NULL", ((path, path) for path, _ in volumes))
            db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                           ((key, json.dumps(value)) for key, value in values.items()))
        api = TreexAPI(self.options.db)
        if measured:
            api.review.start_measurement({"at": meta["scanned_at"] + 60, "volumes": measured})
        return api.get_resource("/api/overview", "")

    def test_overview_compares_a_whole_disk_with_its_used_space(self):
        # 2000 - 900 is not the used space: Linux reserves blocks that are neither used nor free.
        self.assertEqual(self.overview_coverage("/", [("/", {"used": 1000})])["coverage"],
                         {"used": 1000, "uncounted": 300})

    def test_overview_reports_an_index_larger_than_the_used_space(self):
        self.assertEqual(self.overview_coverage("/", [("/", {"used": 600})])["coverage"],
                         {"used": 600, "uncounted": -100})

    def test_overview_adds_up_all_windows_volumes(self):
        volumes = [("C:\\", {"used": 800}), ("D:\\", {"used": 150})]
        self.assertEqual(self.overview_coverage(COMPUTER_ROOT, volumes, platform="win32")["coverage"],
                         {"used": 950, "uncounted": 250})

    def test_overview_omits_used_space_that_cannot_be_compared(self):
        used = {"used": 1000}
        cases = {
            "folder": ("/home/user", [("/home/user", used)], {}),
            "index without used space": ("/", [("/", {})], {}),
            "unavailable volume": (COMPUTER_ROOT, [("C:\\", used), ("D:\\", {"used": None})], {"platform": "win32"}),
            "other volumes in the index": ("/", [("/", used)], {
                "cross_devices": True, "scan_mounts": [["/", "1"], ["/mnt/backup", "2"]]}),
        }
        for name, (root, volumes, changes) in cases.items():
            with self.subTest(name):
                self.options.db.unlink(missing_ok=True)
                self.assertIsNone(self.overview_coverage(root, volumes, **changes)["coverage"])

    def test_overview_compares_skipped_mounts_as_not_counted(self):
        result = self.overview_coverage("/", [("/", {"used": 1000})], cross_devices=False,
                                        scan_mounts=[["/", "1"], ["/proc", "2"]])
        self.assertEqual(result["coverage"], {"used": 1000, "uncounted": 300})

    def test_later_measurement_does_not_change_the_used_space_of_the_scan(self):
        later = [{"path": "/", "location": "/", "device": "1", "total": 2000, "free": 100, "used": 1900}]
        result = self.overview_coverage("/", [("/", {"used": 1000})], measured=later)
        self.assertEqual(result["volumes"][0]["free"], 100)
        self.assertEqual(result["coverage"], {"used": 1000, "uncounted": 300})

    def test_scan_records_used_space_separately_from_free_space(self):
        usage = SimpleNamespace(total=100, used=60, free=35)
        with patch("treex.storage.review_store.shutil.disk_usage", return_value=usage):
            volume = build_index(self.options)["space_sample"]["volumes"][0]
        self.assertEqual((volume["total"], volume["used"], volume["free"]), (100, 60, 35))

    def test_overview_and_scoped_search_use_the_current_index(self):
        project = self.folder / "Project"
        project.mkdir()
        match = project / "MÉMO.txt"
        match.write_bytes(os.urandom(16384))
        (project / "old.txt").write_bytes(os.urandom(8192))
        os.utime(project / "old.txt", (1000, 1000))
        (project / "folder.txt").mkdir()
        (project / "tiny.txt").touch()
        (self.root / "outside.txt").write_bytes(os.urandom(16384))
        meta = build_index(self.options)
        api = TreexAPI(self.options.db)
        generation = str(meta["scanned_at"])
        overview = api.get_resource("/api/overview", "", generation)
        self.assertEqual([item["name"] for item in overview["directories"]], ["Docs"])
        self.assertGreater(overview["volumes"][0]["total"], 0)
        folder_id = overview["directories"][0]["id"]
        filters = f"folder={folder_id}&type=file&min_size=1&modified_after=1001"
        complete = filters + "&modified_before=4102444800&q=m%C3%A9mo&sort=size&offset=0&limit=1"
        page = api.get_resource("/api/search", complete, generation)
        self.assertEqual([item["path"] for item in page["items"]], [str(match)])
        for extra in ("&limit=2", "&unknown=1"):
            with self.assertRaises(APIError):
                api.get_resource("/api/search", complete + extra, generation)
        filtered = api.get_resource("/api/search", filters, generation)
        self.assertEqual([item["path"] for item in filtered["items"]], [str(match)])
        self.assertEqual(api.get_resource("/api/search", filters + "&modified_before=1002", generation)["items"], [])
        self.assertEqual(api.get_resource("/api/search", filters + "&q=m%C3%A9mo", generation), filtered)

    def test_discovery_searches_unicode_and_pages_rankings(self):
        older = self.folder / "\u0422\u0440\u0435\u0443\u0433.txt"
        newer = self.folder / "Larger.data"
        older.write_bytes(b"x")
        newer.write_bytes(b"x" * 65536)
        os.utime(older, (1000000, 1000000))
        build_index(self.options)

        with self.index.connect() as db:
            search = Index.discovery(db, "search", "\u0422\u0420\u0415\u0423\u0413", 10, 0)
            self.assertEqual([node["name"] for node in search["items"]], [older.name])
            largest = Index.discovery(db, "rank", "size", 1, 0)
            self.assertEqual(largest["items"][0]["name"], newer.name)
            self.assertEqual(largest["next_offset"], 1)
            oldest = Index.discovery(db, "rank", "age", 10, 0)
            self.assertEqual([node["name"] for node in oldest["items"]], [older.name, newer.name])

    def test_search_matches_composed_and_decomposed_names(self):
        # macOS often stores decomposed names, while keyboards produce composed text.
        names = [unicodedata.normalize(form, name) for form, name in
                 (("NFD", "Мой йогурт.txt"), ("NFC", "Йогурт 2.txt"), ("NFD", "Café.txt"))]
        for name in names:
            (self.folder / name).touch()
        build_index(self.options)
        api = TreexAPI(self.options.db)
        for query, count in (("йогурт", 2), ("ЙОГУРТ", 2), ("café", 1)):
            for form in ("NFC", "NFD"):
                with self.subTest(query=query, form=form):
                    text = quote(unicodedata.normalize(form, query))
                    self.assertEqual(len(api.get_resource("/api/search", "q=" + text)["items"]), count)

    def test_error_list_contains_only_unavailable_nodes(self):
        (self.folder / "readable").touch()
        build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET error = 'Permission denied (errno 13)' WHERE name = 'Docs'")
        items = TreexAPI(self.options.db).get_resource("/api/errors", "")["items"]
        self.assertEqual([item["name"] for item in items], ["Docs"])

    def test_foreign_and_newer_indexes_are_not_read(self):
        build_index(self.options)
        original = self.options.db.read_bytes()
        for pragma in ("user_version = 99", "user_version = 0", "application_id = 1"):
            with self.subTest(pragma=pragma):
                self.options.db.write_bytes(original)
                with closing(sqlite3.connect(self.options.db)) as db:
                    db.execute("PRAGMA " + pragma)
                with self.assertRaises(APIError) as caught:
                    TreexAPI(self.options.db).get_resource("/api/meta", "")
                self.assertEqual(caught.exception.code, "unsupported_index")

    def test_source_data_of_old_indexes_is_not_shown(self):
        (self.folder / "note").touch()
        build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            layout = " ".join(sql for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))
            self.assertNotIn("origin", layout)
            # Indexes of early versions have this table, column and index.
            db.execute("""CREATE TABLE origins (
                id INTEGER PRIMARY KEY, name TEXT, bundle_id TEXT, confidence TEXT NOT NULL, reason TEXT NOT NULL,
                orphan INTEGER NOT NULL, host TEXT, node_count INTEGER NOT NULL DEFAULT 0)""")
            db.execute("ALTER TABLE nodes ADD COLUMN origin_id INTEGER REFERENCES origins(id)")
            db.execute("CREATE INDEX nodes_origin ON nodes (origin_id) WHERE origin_id IS NOT NULL")
            db.execute("INSERT INTO origins VALUES (1, 'Editor', 'io.example.Editor', 'certain', 'installed_bundle', 0, NULL, 3)")
            db.execute("UPDATE nodes SET origin_id = 1")
            db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", (
                ("catalog_apps", "1"), ("origin_directories", "2"), ("unknown_directories", "1")))
            root, folder = (db.execute("SELECT id FROM nodes WHERE path = ?", (str(path),)).fetchone()[0]
                            for path in (self.root, self.folder))
        for platform in ("linux", "win32", "darwin"):
            api = TreexAPI(self.options.db)
            with self.subTest(platform=platform), patch.object(sys, "platform", platform):
                answers = [api.get_resource(*request) for request in (
                    ("/api/meta", ""), ("/api/node", f"id={root}"), ("/api/children", f"id={root}"),
                    ("/api/search", "q=note"), ("/api/rank", ""))]
                text = json.dumps(answers)
                for word in ("origin", "Editor", "unknown_directories", "catalog_apps"):
                    self.assertNotIn(word, text)
                self.assertNotIn("/api/origins", api.read_routes)

        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET error = 'Permission denied (errno 13)' WHERE id = ?", (folder,))
        job = ScanJob(self.index, None)
        self.addCleanup(job.close)
        with self.index.connect() as db:
            generation = str(Index.meta(db)["scanned_at"])
        job.start(retry_id=folder, generation=generation)
        job.worker.join(10)
        self.assertEqual(job.status()["state"], "succeeded", job.status())

    def test_only_existing_absolute_paths_are_revealed(self):
        existing = self.folder / "note"
        existing.touch()
        with patch.object(filesystem, "reveal", create=True) as reveal:
            for path in ("note", os.path.join("Docs", "note"), str(self.folder / "gone")):
                with self.subTest(path=path), self.assertRaises(APIError) as caught:
                    TreexAPI.show_path(path)
                self.assertEqual(caught.exception.status, 404)
            reveal.assert_not_called()
            TreexAPI.show_path(str(existing))
            reveal.assert_called_once_with(str(existing))

    def test_closing_the_window_stops_a_running_scan(self):
        build_index(self.options)
        original = self.options.db.read_bytes()
        started = threading.Event()

        def endless(options, *, cancelled, **_):
            started.set()
            for _ in range(500):
                if cancelled():
                    raise InterruptedError()
                time.sleep(0.02)
            raise TimeoutError("The scan was not stopped")

        api = TreexAPI(self.options.db, self.root)
        with patch("treex.api.scan_jobs.build_index", endless):
            api.start_scan("/api/scan", "")
            self.assertTrue(started.wait(5))
            api.scans.close(cancel=True)
        self.assertEqual(api.scans.status()["state"], "cancelled")
        self.assertEqual(self.options.db.read_bytes(), original)

    def test_revealed_child_is_not_counted_twice_or_subtracted_outside_filters(self):
        for name in ("first", "second", "found", ".secret"):
            (self.root / name).touch()
        meta = build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("""UPDATE nodes SET size_total = CASE name
                        WHEN 'first' THEN 30 WHEN 'second' THEN 20 WHEN 'Docs' THEN 15 ELSE 10 END""")
            db.execute("UPDATE nodes SET is_hidden = 1 WHERE name = '.secret'")
            ids = dict(db.execute("SELECT name, id FROM nodes"))
        api = TreexAPI(self.options.db)
        self.addCleanup(api.scans.close)

        def page(name, offset=0, minimum=1):
            query = (f"id={meta['root_id']}&hidden=0&files=1&errors=1&min_size={minimum}"
                     f"&offset={offset}&limit=1&reveal={ids[name]}")
            return api.get_resource("/api/children", query)

        first = page("found")
        self.assertEqual(first["remaining"], {"count": 2, "size_total": 35, "incomplete": 0})
        self.assertEqual(page("first")["remaining"]["count"], 3)
        self.assertEqual(page(".secret")["remaining"]["count"], 3)
        self.assertEqual(page("found", minimum=20)["remaining"]["size_total"], 20)
        final = page("found", offset=2)
        self.assertIsNone(final["next_offset"])
        self.assertEqual(final["remaining"], {"count": 0, "size_total": 0, "incomplete": 0})

    def test_tree_page_totals_are_reused_only_for_matching_filters_and_index(self):
        for i in range(12):
            (self.root / str(i)).touch()
        meta = build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET size_total=id*10 WHERE parent_id IS NOT NULL")
            db.execute("UPDATE nodes SET is_hidden=1 WHERE name='1'")
            db.execute("UPDATE nodes SET error='denied' WHERE name='2'")
            ids = dict(db.execute("SELECT name, id FROM nodes"))
        traces = []

        def page(offset, limit=2, **filters):
            args = dict(hidden=False, files=True, min_size=0)
            with self.index.connect() as db:
                db.set_trace_callback(traces.append)
                return Index.children(db, meta["root_id"], limit=limit, offset=offset, **{**args, **filters})

        def sums():
            return sum("SUM(size_total)" in sql for sql in traces)

        first = page(0)
        second = page(2, 3)
        self.assertEqual(sums(), 1)
        self.assertEqual(second["remaining"]["count"], first["remaining"]["count"] - 3)
        self.assertEqual(second["remaining"]["size_total"], first["remaining"]["size_total"] -
                         sum(node["size_total"] for node in second["items"]))
        self.assertEqual(page(0, 5)["remaining"], second["remaining"])
        self.assertEqual(sums(), 1)
        self.assertEqual(page(0, hidden=True)["remaining"]["count"], first["remaining"]["count"] + 1)
        self.assertEqual(page(0, errors=False)["remaining"]["count"], first["remaining"]["count"] - 1)
        self.assertEqual(page(0, reveal=second["items"][0]["id"])["remaining"]["count"],
                         first["remaining"]["count"] - 1)
        self.assertEqual(page(0, reveal=ids["1"])["remaining"], first["remaining"])
        self.assertEqual(sums(), 5)
        meta = build_index(self.options)
        self.assertEqual(page(0)["remaining"]["size_total"], 0)
        self.assertEqual(sums(), 6)

    def test_tree_total_above_sqlite_integer_range_keeps_an_exact_remainder(self):
        for name in ("large", "small"):
            (self.root / name).touch()
        meta = build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET size_total=? WHERE name='large'", (2**63 - 1,))
            db.execute("UPDATE nodes SET size_total=123 WHERE name='small'")
        with self.index.connect() as db:
            result = Index.children(db, meta["root_id"], limit=1, offset=0, hidden=True, files=True, min_size=0)
            self.assertEqual(result["remaining"], {"count": 2, "size_total": 123, "incomplete": 0})

    def test_partial_tail_on_an_older_index_with_a_hidden_skip(self):
        (self.folder / ".hidden").mkdir()
        (self.root / "larger").write_bytes(os.urandom(16384))
        meta = build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("DROP INDEX nodes_gaps")
            db.execute("UPDATE nodes SET skip_reason = 'device_boundary' WHERE name = '.hidden'")
        with self.index.connect() as db:
            self.assertFalse(Index.overview(db)["more_directories"])
            self.assertTrue(Index.overview(db)["partial"])
            args = dict(limit=1, offset=0, hidden=0, files=1, min_size=0)
            result = Index.children(db, meta["root_id"], **args)
            self.assertEqual(result["remaining"]["incomplete"], 1)
            folder_id = Index.overview(db)["directories"][0]["id"]
            page = Index.children(db, meta["root_id"], reveal=folder_id, **args)
            self.assertEqual(page["remaining"], {"count": 0, "size_total": 0, "incomplete": 0})

    def test_nested_gaps_and_overview_limit_are_based_on_index_only(self):
        blocked = self.folder / "Private"
        blocked.mkdir()
        (self.folder / "data").write_bytes(os.urandom(16384))
        for i in range(12):
            (self.root / f"empty{i}").mkdir()
        original = filesystem.open_directory

        def denied(path, *args):
            if path == str(blocked):
                raise PermissionError(errno.EACCES, "Denied")
            return original(path, *args)

        with patch.object(filesystem, "open_directory", side_effect=denied):
            meta = build_index(self.options)
        api = TreexAPI(self.options.db)
        self.addCleanup(api.scans.close)
        with patch.object(filesystem, "metadata", side_effect=AssertionError):
            overview = api.get_resource("/api/overview", "")
            self.assertTrue(overview["more_directories"])
            self.assertEqual(len(overview["directories"]), 12)
            self.assertTrue(overview["partial"])
            folder = overview["directories"][0]
            self.assertTrue(folder["partial"])
            self.assertFalse(overview["directories"][1].get("partial"))
            self.assertTrue(api.get_resource("/api/search", "q=Docs")["items"][0]["partial"])
            api.action("/api/review/add", f"id={folder['id']}", str(meta["scanned_at"]))
            with api.index.connect() as db:
                self.assertTrue(Index.node(db, folder["id"])["partial"])
                self.assertTrue(Index.children(db, meta["root_id"], limit=1, offset=0, hidden=1,
                                               files=1, min_size=0)["items"][0]["partial"])
                denied_id = db.execute("SELECT id FROM nodes WHERE error IS NOT NULL").fetchone()[0]
        api.scans.start(retry_id=denied_id, generation=str(meta["scanned_at"]))
        api.scans.worker.join(10)
        self.assertEqual(api.scans.status()["state"], "succeeded")
        self.assertFalse(api.get_resource("/api/overview", "")["partial"])
        saved = api.get_resource("/api/review", "")["items"][0]
        self.assertTrue(saved["partial"])
        self.assertFalse(saved["node"].get("partial"))

    def test_search_scope_requires_indexed_bundle_contents(self):
        package = self.folder / "Example.app"
        nested = package / "Contents" / "Nested.app"
        nested.mkdir(parents=True)
        (nested / "match.txt").touch()
        (self.folder / "match.txt").touch()
        api = TreexAPI(self.options.db)
        with patch.object(filesystem, "is_bundle", side_effect=lambda name: name.endswith(".app")):
            for expanded in (False, True):
                build_index(ScanOptions(root=self.root, db=self.options.db, follow_bundles=expanded))
                node = api.get_resource("/api/search", "q=Example.app")["items"][0]
                self.assertEqual(node["type"], "bundle")
                query = f"q=match&folder={node['id']}"
                if not expanded:
                    with self.assertRaises(APIError) as caught:
                        api.get_resource("/api/search", query)
                    self.assertEqual(caught.exception.code, "node_missing")
                    continue
                rows = api.get_resource("/api/search", query)["items"]
                self.assertEqual([row["path"] for row in rows], [str(nested / "match.txt")])
                with self.assertRaises(APIError):
                    api.get_resource("/api/search", f"folder={rows[0]['id']}")

    def test_tree_pages_and_scope_match_legacy_index(self):
        for name in (".hidden", "blocked", "skipped", "a", "z"):
            (self.root / name).touch()
        inside = self.folder / "App"
        inside.mkdir()
        (inside / "nested").touch()
        meta = build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET type = 'bundle' WHERE name = 'App'")
            db.execute("UPDATE nodes SET is_hidden = 1 WHERE name = '.hidden'")
            db.execute("UPDATE nodes SET size_total = 10 WHERE name IN ('a', 'z', '.hidden')")
            db.execute("UPDATE nodes SET size_total = 2, error = 'denied' WHERE name = 'blocked'")
            db.execute("UPDATE nodes SET skip_reason = 'device_boundary' WHERE name = 'skipped'")
            folder = db.execute("SELECT id FROM nodes WHERE name = 'Docs'").fetchone()[0]

        def read_pages():
            with self.index.connect() as db:
                page_args = dict(limit=2, hidden=False, files=True, min_size=0)
                pages = [Index.children(db, meta["root_id"], offset=i, **page_args) for i in (0, 2, 4)]
                self.assertEqual(pages[0]["items"][0]["name"], "blocked")
                self.assertEqual([p["next_offset"] for p in pages], [2, 4, None])
                self.assertEqual(pages[0]["remaining"], {"count": 3, "size_total": 10, "incomplete": 1})
                self.assertEqual(pages[2]["remaining"], {"count": 0, "size_total": 0, "incomplete": 0})
                ids = [row["id"] for page in pages for row in page["items"]]
                self.assertEqual(len(set(ids)), 5)
                results = Index.discovery(db, "search", "", 25, 0, {"folder": folder})
                self.assertEqual([item["name"] for item in results["items"]], ["App", "nested"])
                self.assertEqual(Index.find_path(db, str(inside / "nested"))["name"], "nested")
                return pages

        current = read_pages()
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.executescript("""
                DROP INDEX nodes_tree;
                DROP INDEX nodes_parent_name;
                DROP INDEX nodes_folders;
                DROP INDEX nodes_project_names;
                CREATE INDEX nodes_parent ON nodes (parent_id);
                CREATE INDEX nodes_parent_size ON nodes (parent_id, size_total DESC);
            """)
        self.assertEqual(read_pages(), current)

    def test_skipped_children_make_remaining_size_incomplete(self):
        (self.folder / "data").write_bytes(os.urandom(16384))
        skipped = self.root / "volume"
        skipped.mkdir()
        meta = build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET skip_reason = 'device_boundary' WHERE path = ?", (str(skipped),))
        with self.index.connect() as db:
            result = Index.children(db, meta["root_id"], limit=1, offset=0, hidden=True, files=True, min_size=0)
            self.assertEqual(result["remaining"]["incomplete"], 1)

    def test_errors_toggle_and_prioritize_nodes_with_unknown_sizes(self):
        empty = self.root / "Blocked"
        empty.mkdir()
        build_index(self.options)
        with closing(sqlite3.connect(self.options.db)) as db, db:
            db.execute("UPDATE nodes SET error = 'Operation not permitted (errno 1)' WHERE path = ?", (str(empty),))
        args = dict(limit=20, offset=0, hidden=False, files=False, min_size=1)
        with self.index.connect() as db:
            visible = Index.children(db, 1, **args)["items"]
            self.assertEqual([node["name"] for node in visible], ["Blocked"])
            self.assertEqual(Index.children(db, 1, errors=False, **args)["items"], [])


if __name__ == "__main__":
    unittest.main()
