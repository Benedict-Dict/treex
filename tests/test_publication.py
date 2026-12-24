"""Publication and stored state must survive races, crashes, plain filesystems and renumbered volumes."""

import errno
import json
import multiprocessing
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from treex.api.routes import TreexAPI
from treex.platforms import filesystem
from treex.scanning.scan import SCHEMA_VERSION, ScanOptions, build_index, retry_index
from treex.storage.index_reader import APIError

PROJECT = Path(__file__).resolve().parent.parent
CHANGED = "The index changed"
# macOS and Linux report a missing hard link operation differently.
NO_LINK_CODES = (errno.ENOTSUP, errno.EPERM)


def without_hard_links(code=errno.ENOTSUP):
    return patch("os.link", side_effect=OSError(code, os.strerror(code)))


def hold_scan(options, retry, stage, reached, release, outcome):
    """Run in a child process: stop once at the given stage until the parent releases or kills it."""
    waiting = True

    def pause(event=None):
        nonlocal waiting
        if waiting and (event is None or event.visited):
            waiting = False
            reached.set()
            if not release.wait(30):
                raise TimeoutError("The parent did not resume the scan")

    try:
        if retry:
            retry_index(options, *retry, **{stage: pause})
        else:
            build_index(options, **{stage: pause})
    except ValueError as error:
        outcome.send(str(error))
    else:
        outcome.send("published")


def race_first_scans(options, barrier, outcome):
    """Run in two child processes: meet right before each first publication."""
    results = []
    with without_hard_links():
        for item in options:
            try:
                results.append(build_index(item, begin_publish=lambda: barrier.wait(20))["scanned_at"])
            except ValueError as error:
                results.append(str(error))
    outcome.send(results)


class HeldScan:
    def __init__(self, options, *, retry=None, stage="progress"):
        context = multiprocessing.get_context("spawn")
        self.reached, self.release = context.Event(), context.Event()
        self.outcome, sender = context.Pipe(duplex=False)
        self.process = context.Process(target=hold_scan,
                                       args=(options, retry, stage, self.reached, self.release, sender))
        self.process.start()
        sender.close()

    def wait(self):
        if not self.reached.wait(20):
            raise AssertionError("The scan did not reach the requested stage")

    def kill(self):
        self.process.kill()
        self.process.join(10)

    def finish(self):
        self.release.set()
        self.process.join(20)
        return self.outcome.recv() if self.outcome.poll() else f"exit code {self.process.exitcode}"

    def close(self):
        if self.process.is_alive():
            self.kill()
        self.outcome.close()


class PublicationCase(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory(prefix="treex-test-")
        self.addCleanup(storage.cleanup)
        self.base = Path(storage.name).resolve()
        self.root = self.base / "root"
        self.branch = self.root / "branch"
        self.branch.mkdir(parents=True)
        self.file = self.branch / "draft"
        self.file.write_bytes(b"draft" * 1000)
        self.use("index.sqlite")

    def use(self, name):
        self.db = self.base / name
        self.options = ScanOptions(root=self.root, db=self.db)

    def query(self, sql, *params):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute(sql, params).fetchall()

    def node(self, path):
        return self.query("SELECT id FROM nodes WHERE path = ?", str(path))[0][0]

    def names(self):
        return {row[0] for row in self.query("SELECT name FROM nodes")}

    def generation(self):
        return json.loads(self.query("SELECT value FROM meta WHERE key = 'scanned_at'")[0][0])

    def working_files(self):
        prefix = f".{self.db.name}.treex-"
        return {path.name for path in self.base.iterdir()
                if path.name.startswith(prefix) and path.name != prefix + "publish.lock"}

    def scan_elsewhere(self):
        subprocess.run([sys.executable, "-m", "treex.scanning.scan", "--root", str(self.root), "--db", str(self.db)],
                       cwd=PROJECT, check=True, capture_output=True, timeout=30)

    def hold(self, **settings):
        held = HeldScan(self.options, **settings)
        self.addCleanup(held.close)
        held.wait()
        return held

    def api(self):
        api = TreexAPI(self.db)
        self.addCleanup(api.scans.close)
        return api

    def take(self, api, **params):
        api.start_scan("/api/snapshots/create", urlencode(params), str(self.generation()))
        api.scans.worker.join(10)
        state = api.scans.status()
        self.assertEqual(state["state"], "succeeded", state)
        return state["snapshot_id"]

    def assert_valid_index(self):
        self.assertEqual(self.query("PRAGMA integrity_check"), [("ok",)])
        self.assertIn(self.file.name, self.names())


class FilesystemWithoutHardLinksTests(PublicationCase):
    def test_first_scan_and_saved_data_work(self):
        for code in NO_LINK_CODES:
            with self.subTest(code=errno.errorcode[code]), without_hard_links(code):
                self.use(f"{code}.sqlite")
                meta = build_index(self.options)
                self.assert_valid_index()
                self.assertEqual(meta["file_count"], 1)
                version = str(meta["scanned_at"])
                api = self.api()
                self.assertEqual(api.action("/api/review/add", f"id={self.node(self.file)}", version), {"added": True})
                measured = api.action("/api/space/start", "", version)
                snapshot = self.take(api, id=self.node(self.branch))

                fresh = self.api()
                self.assertEqual([row["path"] for row in fresh.get_resource("/api/review", "")["items"]],
                                 [str(self.file)])
                self.assertEqual(fresh.get_resource("/api/space", ""), measured)
                self.assertEqual([row["id"] for row in fresh.get_resource("/api/snapshots", "")["items"]], [snapshot])
                created = {path.name for path in self.base.iterdir() if self.db.name in path.name}
                self.assertEqual(created - {f".{self.db.name}.treex-publish.lock"},
                                 {self.db.name, f"{self.db.name}.review.sqlite"})

    def test_each_store_can_be_the_first_one_created(self):
        build_index(self.options)
        version = str(self.generation())
        folder, file = self.node(self.branch), self.node(self.file)
        store = Path(f"{self.db}.review.sqlite")
        actions = {
            "saved": lambda api: api.action("/api/review/add", f"id={file}", version),
            "space": lambda api: api.action("/api/space/start", "", version),
            "snapshot": lambda api: self.take(api, id=folder),
        }
        for name, action in actions.items():
            with self.subTest(first=name), without_hard_links():
                store.unlink(missing_ok=True)
                action(self.api())
                self.assertTrue(store.is_file())

    def test_scan_and_retry_replace_an_existing_index(self):
        with without_hard_links():
            meta = build_index(self.options)
            (self.branch / "second").touch()
            retry_index(self.options, self.node(self.branch), meta["scanned_at"])
            self.assertIn("second", self.names())
            (self.branch / "third").touch()
            build_index(self.options)
        self.assertIn("third", self.names())
        self.assertEqual(self.working_files(), set())


class CompetingWritersTests(PublicationCase):
    def test_first_publication_keeps_an_index_published_before_it(self):
        def publish_other():
            (self.root / "winner").touch()
            build_index(self.options)
            winner.append(self.db.read_bytes())

        for links in (True, False):
            with self.subTest(hard_links=links):
                self.use(f"links-{links}.sqlite")
                winner = []
                with nullcontext() if links else without_hard_links():
                    with self.assertRaisesRegex(ValueError, CHANGED):
                        build_index(self.options, begin_publish=publish_other)
                self.assertEqual(self.db.read_bytes(), winner[0])
                self.assertEqual(self.working_files(), set())

    def test_first_publication_keeps_an_index_that_appears_at_the_last_moment(self):
        build_index(self.options)
        winner = self.db.read_bytes()
        link = os.link
        for links in (True, False):
            with self.subTest(hard_links=links):
                self.use(f"late-{links}.sqlite")

                def late_winner(source, target, **kwargs):
                    if not self.db.exists():
                        self.db.write_bytes(winner)
                    if not links:
                        raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))
                    link(source, target, **kwargs)

                with patch("os.link", side_effect=late_winner) as attempt:
                    try:
                        build_index(self.options)
                    except ValueError as error:
                        self.assertRegex(str(error), CHANGED)
                    else:
                        self.assertFalse(attempt.called, "The scan replaced an index that it did not know")
                        self.skipTest("Publication does not use os.link, so this moment cannot be simulated")
                self.assertEqual(self.db.read_bytes(), winner)
                self.assertEqual(self.working_files(), set())

    def test_simultaneous_first_scans_without_hard_links_have_one_winner(self):
        context = multiprocessing.get_context("spawn")
        options = [ScanOptions(root=self.root, db=self.base / f"race-{number}.sqlite") for number in range(12)]
        barrier = context.Barrier(2)
        outcomes, writers = [], []
        for _ in range(2):
            receiver, sender = context.Pipe(duplex=False)
            self.addCleanup(receiver.close)
            writer = context.Process(target=race_first_scans, args=(options, barrier, sender))
            writer.start()
            sender.close()
            outcomes.append(receiver)
            writers.append(writer)
        for writer in writers:
            self.addCleanup(lambda writer=writer: writer.is_alive() and writer.kill())
            writer.join(30)
        self.assertEqual([writer.exitcode for writer in writers], [0, 0])
        for item, results in zip(options, zip(*(receiver.recv() for receiver in outcomes))):
            published = [result for result in results if isinstance(result, float)]
            rejected = [result for result in results if isinstance(result, str)]
            self.assertEqual(len(published), 1, results)
            self.assertRegex(rejected[0], CHANGED)
            self.use(item.db.name)
            self.assertEqual(self.generation(), published[0])
            self.assertEqual(self.working_files(), set())

    def run_with_competitor(self, kind, stage, publish):
        """Start a scan of the given kind and let another one publish at the given stage."""
        self.use(f"{kind}-{stage}.sqlite")
        winner = []
        if kind != "first":
            generation = build_index(self.options)["scanned_at"]
            node = self.node(self.branch)

        def compete(event=None):
            if not winner and (event is None or event.visited):
                publish()
                winner.append(self.db.read_bytes())

        with self.assertRaisesRegex(ValueError, CHANGED):
            if kind == "retry":
                retry_index(self.options, node, generation, **{stage: compete})
            else:
                build_index(self.options, **{stage: compete})
        self.assertEqual(self.db.read_bytes(), winner[0])
        self.assertEqual(self.working_files(), set())

    def test_index_published_during_the_walk_is_kept(self):
        for kind in ("first", "full", "retry"):
            with self.subTest(kind=kind):
                self.run_with_competitor(kind, "progress", self.scan_elsewhere)

    def test_index_published_right_before_publication_is_kept(self):
        for kind in ("full", "retry"):
            with self.subTest(kind=kind):
                self.run_with_competitor(kind, "begin_publish", lambda: build_index(self.options))

    def test_folder_retry_published_during_a_full_scan_is_kept(self):
        def retry():
            retry_index(self.options, self.node(self.branch), self.generation())

        self.run_with_competitor("full", "progress", retry)


class SchemaVersionTests(PublicationCase):
    def set_version(self, version):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute(f"PRAGMA user_version = {version}")

    def test_newer_index_is_never_replaced(self):
        for version in (SCHEMA_VERSION + 1, SCHEMA_VERSION + 100):
            for kind in ("full", "retry"):
                with self.subTest(version=version, kind=kind):
                    self.use(f"{kind}-{version}.sqlite")
                    generation = build_index(self.options)["scanned_at"]
                    node = self.node(self.branch)
                    self.set_version(version)
                    before = self.db.read_bytes()
                    with self.assertRaises(ValueError):
                        if kind == "full":
                            build_index(self.options)
                        else:
                            retry_index(self.options, node, generation)
                    self.assertEqual(self.db.read_bytes(), before)
                    self.assertEqual(self.working_files(), set())

    def test_index_that_becomes_newer_during_a_scan_is_kept(self):
        build_index(self.options)
        for stage in ("progress", "begin_publish"):
            with self.subTest(stage=stage):
                self.set_version(SCHEMA_VERSION)
                newer = []

                def upgrade(event=None):
                    if not newer:
                        self.set_version(SCHEMA_VERSION + 1)
                        newer.append(self.db.read_bytes())

                with self.assertRaises(ValueError):
                    build_index(self.options, **{stage: upgrade})
                self.assertEqual(self.db.read_bytes(), newer[0])
                self.assertEqual(self.working_files(), set())

    def test_command_line_scanner_reports_a_newer_index(self):
        build_index(self.options)
        self.set_version(SCHEMA_VERSION + 1)
        before = self.db.read_bytes()
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            self.scan_elsewhere()
        self.assertEqual(failure.exception.returncode, 1)
        self.assertIn(b"Treex: ", failure.exception.stderr)
        self.assertNotIn(b"Traceback", failure.exception.stderr)
        self.assertEqual(self.db.read_bytes(), before)

    def test_supported_versions_are_replaced(self):
        for version in range(1, SCHEMA_VERSION + 1):
            with self.subTest(version=version):
                build_index(self.options)
                self.set_version(version)
                (self.root / f"after-{version}").touch()
                build_index(self.options)
                self.assertIn(f"after-{version}", self.names())
                self.assertEqual(self.query("PRAGMA user_version"), [(SCHEMA_VERSION,)])


class LeftoverTests(PublicationCase):
    def leave_files(self, **settings):
        self.hold(**settings).kill()
        abandoned = self.working_files()
        self.assertTrue(abandoned, "The killed scan left nothing to clean")
        for name in abandoned:
            if not name.endswith(("-journal", "-wal", "-shm")):
                (self.base / f"{name}-journal").touch()
        return self.working_files()

    def test_next_scan_removes_files_of_a_killed_scan(self):
        # Brackets are wildcards in glob patterns.
        for name, stage in (("index.sqlite", "progress"), ("index.sqlite", "begin_publish"),
                            ("index[1].sqlite", "progress")):
            with self.subTest(name=name, stage=stage):
                self.use(name)
                self.leave_files(stage=stage)
                build_index(self.options)
                self.assertEqual(self.working_files(), set())
                self.assert_valid_index()

    def test_next_scan_removes_files_of_a_killed_retry(self):
        generation = build_index(self.options)["scanned_at"]
        self.leave_files(retry=(self.node(self.branch), generation), stage="begin_publish")
        build_index(self.options)
        self.assertEqual(self.working_files(), set())

    def test_only_files_of_dead_scans_are_removed(self):
        for stage in ("progress", "begin_publish"):
            with self.subTest(stage=stage):
                self.use(f"{stage}.sqlite")
                running = self.hold(stage=stage)
                live = self.working_files()
                self.assertGreater(self.leave_files(stage=stage), live)

                def stop(event):
                    raise RuntimeError("fixture")

                with self.assertRaisesRegex(RuntimeError, "fixture"):
                    build_index(self.options, progress=stop)
                self.assertLessEqual(live, self.working_files())
                self.assertEqual(running.finish(), "published")
                self.assert_valid_index()
                build_index(self.options)
                self.assertEqual(self.working_files(), set())

    def test_running_scan_loses_cleanly_to_a_scan_that_cleans_up(self):
        generation = build_index(self.options)["scanned_at"]
        for retry in (None, (self.node(self.branch), generation)):
            with self.subTest(retry=bool(retry)):
                if retry:
                    retry = (self.node(self.branch), self.generation())
                running = self.hold(retry=retry)
                live = self.working_files()
                build_index(self.options)
                self.assertLessEqual(live, self.working_files())
                winner = self.db.read_bytes()
                self.assertRegex(running.finish(), CHANGED)
                self.assertEqual(self.db.read_bytes(), winner)
                self.assertEqual(self.working_files(), set())

    def test_scan_leaves_files_of_other_indexes_alone(self):
        self.use("other.sqlite")
        running = self.hold()
        live = self.working_files()
        self.use("index.sqlite")
        build_index(self.options)
        self.use("other.sqlite")
        self.assertLessEqual(live, self.working_files())
        self.assertEqual(running.finish(), "published")


class FailedReplacementTests(PublicationCase):
    def full_disk(self):
        return patch("os.replace", side_effect=OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)))

    def test_old_index_survives(self):
        generation = build_index(self.options)["scanned_at"]
        node = self.node(self.branch)
        before = self.db.read_bytes()
        (self.branch / "new").touch()
        for kind, scan in (("full", lambda: build_index(self.options)),
                           ("retry", lambda: retry_index(self.options, node, generation))):
            with self.subTest(kind=kind):
                with self.full_disk(), self.assertRaises(OSError) as failure:
                    scan()
                self.assertEqual(failure.exception.errno, errno.ENOSPC)
                self.assertEqual(self.db.read_bytes(), before)
                self.assertEqual(self.working_files(), set())

    def test_failed_first_publication_leaves_no_broken_index(self):
        with without_hard_links(), self.full_disk():
            try:
                build_index(self.options)
            except OSError:
                self.assertFalse(self.db.exists())
        self.assertEqual(self.working_files(), set())
        build_index(self.options)
        self.assert_valid_index()


class RenumberedVolumeTests(PublicationCase):
    """Give the closed databases another device number, as if the volume was mounted under a new one."""

    def setUp(self):
        super().setUp()
        info = filesystem.metadata(str(self.file))
        self.device = str(info.st_dev)
        self.reports_creation = getattr(info, "st_birthtime", None) is not None
        self.renumbered = set()
        self.numbers = iter(range(info.st_dev + 1000, info.st_dev + 2000))

    def renumber(self):
        other = str(next(self.numbers))
        with closing(sqlite3.connect(self.db)) as db, db:
            changed = db.execute("UPDATE entry_identities SET device = ? WHERE device = ?",
                                 (other, self.device)).rowcount
            db.execute("UPDATE hidden_links SET device = ? WHERE device = ?", (other, self.device))
            self.change_move_keys(db, "nodes", other)
        store = Path(f"{self.db}.review.sqlite")
        if not store.exists():
            self.assertGreater(changed, 0)
            return
        with closing(sqlite3.connect(store)) as db, db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "snapshots" in tables:
                changed += db.execute("UPDATE snapshots SET device = ? WHERE device = ?",
                                      (other, self.device)).rowcount
                self.change_move_keys(db, "snapshot_entries", other)
            for key, value in db.execute("SELECT id, fingerprint FROM review_items").fetchall():
                fingerprint = json.loads(value)
                self.assertEqual(str(fingerprint[0]), self.device)
                fingerprint[0] = type(fingerprint[0])(other)
                db.execute("UPDATE review_items SET fingerprint = ? WHERE id = ?", (json.dumps(fingerprint), key))
        # A later snapshot may keep the number of its series, so only the first change is certain.
        if self.db not in self.renumbered:
            self.assertGreater(changed, 0)
        self.renumbered.add(self.db)

    def change_move_keys(self, db, table, other):
        db.execute(f"""UPDATE {table} SET move_key = ? || substr(move_key, instr(move_key, ':'))
                       WHERE substr(move_key, 1, instr(move_key, ':')) = ?""", (other, self.device + ":"))

    def require_creation_time(self):
        if not self.reports_creation:
            self.skipTest("The system reports no creation time")

    def save(self, path):
        version = str(build_index(self.options)["scanned_at"])
        self.api().action("/api/review/add", f"id={self.node(path)}", version)

    def checked_state(self):
        api = self.api()
        api.action("/api/review/check", "", None)
        return api.get_resource("/api/review", "")["items"][0]["state"]

    def test_untouched_saved_file_is_unchanged(self):
        self.save(self.file)
        self.assertEqual(self.checked_state(), "unchanged")
        self.renumber()
        self.assertEqual(self.checked_state(), "unchanged")

    def test_edited_saved_file_is_changed(self):
        self.save(self.file)
        self.renumber()
        self.file.write_bytes(b"edited")
        self.assertEqual(self.checked_state(), "changed")

    def test_replaced_saved_file_is_changed(self):
        self.save(self.file)
        info = self.file.stat()
        copy = self.branch / "copy"
        shutil.copyfile(self.file, copy)
        copy.chmod(info.st_mode)
        os.utime(copy, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertNotEqual(copy.stat().st_ino, info.st_ino)
        os.replace(copy, self.file)
        self.assertEqual(self.checked_state(), "changed")
        self.renumber()
        self.assertEqual(self.checked_state(), "changed")

    def totals(self):
        rows = self.query("SELECT path, size_total, apparent_total, file_count FROM nodes ORDER BY path")
        return {path: values for path, *values in rows}

    def test_folder_retries_keep_hard_link_totals(self):
        outside = self.root / "outside"
        package = self.root / "Example.app" / "Contents"
        outside.mkdir()
        package.mkdir(parents=True)
        for number, folder in enumerate((self.branch, outside, package)):
            os.link(self.file, folder / f"link-{number}")
        (outside / "own").write_bytes(b"own" * 5000)
        os.link(outside / "own", package / "own")
        build_index(self.options)
        self.renumber()
        (self.branch / "new").write_bytes(b"new" * 5000)
        os.link(self.branch / "new", self.branch / "new link")
        for folder in (self.branch, outside):
            retry_index(self.options, self.node(folder), self.generation())
        retried = self.totals()
        self.assertIn(str(self.branch / "new link"), retried)
        build_index(self.options)
        self.assertEqual(retried, self.totals())

    def test_move_between_full_scans_is_recognized(self):
        self.require_creation_time()
        build_index(self.options)
        self.renumber()
        moved = self.root / "moved"
        self.file.rename(moved)
        build_index(self.options)
        rows = self.api().get_resource("/api/history", "view=files")["items"]
        self.assertEqual([(row["status"], row["old_path"], row["path"]) for row in rows],
                         [("moved", str(self.file), str(moved))])

    def compare(self, before, after):
        query = urlencode({"before": before, "after": after, "view": "files", "metric": "logical"})
        rows = self.api().get_resource("/api/snapshots/compare", query)["items"]
        return {Path(row["path"]).name: row for row in rows}

    def test_snapshots_stay_in_one_series(self):
        self.require_creation_time()
        growing = self.branch / "growing"
        for rescan in (False, True):
            with self.subTest(rescan=rescan):
                self.use(f"rescan-{rescan}.sqlite")
                growing.write_bytes(b"1")
                build_index(self.options)
                taken = [self.take(self.api(), id=self.node(self.branch))]
                for size in (10, 100):
                    self.renumber()
                    if rescan:
                        build_index(self.options)
                    growing.write_bytes(b"1" * size)
                    taken.append(self.take(self.api(), snapshot=taken[0]))
                grouped = self.api().get_resource("/api/snapshots", "grouped=1")
                self.assertEqual(len(grouped["paths"]), 1)
                self.assertEqual({row["id"] for row in grouped["items"]}, set(taken))
                self.assertEqual(self.compare(taken[0], taken[1])["growing"]["delta"], 9)
                self.assertEqual(self.compare(taken[0], taken[2])["growing"]["delta"], 99)

    def test_move_between_snapshots_is_recognized(self):
        self.require_creation_time()
        build_index(self.options)
        first = self.take(self.api(), id=self.node(self.branch))
        self.renumber()
        self.file.rename(self.branch / "moved")
        second = self.take(self.api(), snapshot=first)
        rows = self.compare(first, second)
        self.assertEqual(set(rows), {"moved"})
        self.assertEqual((rows["moved"]["status"], rows["moved"]["old_path"]), ("moved", str(self.file)))

    def test_another_folder_at_the_same_path_starts_its_own_series(self):
        self.require_creation_time()

        def recreate():
            self.branch.rename(self.base / "old")
            self.branch.mkdir()

        def backdate():
            # macOS moves the creation time back together with the modification time.
            os.utime(self.branch, (1000, 1000))

        for change in (recreate, backdate):
            with self.subTest(change=change.__name__):
                self.use(f"{change.__name__}.sqlite")
                build_index(self.options)
                created = filesystem.metadata(str(self.branch)).st_birthtime
                first = self.take(self.api(), id=self.node(self.branch))
                self.renumber()
                change()
                if filesystem.metadata(str(self.branch)).st_birthtime == created:
                    self.skipTest("The creation time cannot be changed this way")
                build_index(self.options)
                second = self.take(self.api(), id=self.node(self.branch))
                self.assertEqual(len(self.api().get_resource("/api/snapshots", "grouped=1")["paths"]), 2)
                with self.assertRaises(APIError):
                    self.compare(first, second)


if __name__ == "__main__":
    unittest.main()
