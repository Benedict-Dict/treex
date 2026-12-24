"""Explicit folder measurements. Keep metadata in the review store, never in the main index."""

import os
import sqlite3
import stat
import sys
import threading
import time
from contextlib import closing

from treex.indexing.devices import renumber
from treex.indexing.paths import display_text, sqlite_text
from treex.indexing.schema import SCHEMA, SCHEMA_VERSION
from treex.indexing.traversal import Scanner
from treex.platforms import filesystem
from treex.storage.review_store import validate_store
from treex.storage.scan_history import ADD_CHANGE, DIFF_TABLE, change_page, changes, pair_moves, snapshot_query


class Snapshots:
    def __init__(self, review):
        self.review = review
        self.lock = threading.Lock()
        self.cached_pair = None
        self.cache = None

    def available(self):
        with self.review.read() as db:
            return db.execute("SELECT 1 FROM snapshots WHERE platform = ? LIMIT 1", (sys.platform,)).fetchone() is not None

    @staticmethod
    def raw_path(db, snapshot_id):
        row = db.execute(
            "SELECT path FROM snapshots WHERE id = ? AND platform = ?", (snapshot_id, sys.platform)
        ).fetchone()
        return row["path"] if row else None

    def catalog(self):
        with self.review.read() as db:
            rows = db.execute("""
                SELECT id, path, title, measured_at, allocated, logical, files, folders, unavailable,
                       MIN(id) OVER (PARTITION BY path, device, platform, exclusions) AS series
                FROM snapshots WHERE platform = ? ORDER BY id DESC
            """, (sys.platform,))
            return [{**dict(row), "path": display_text(row["path"])} for row in rows]

    def series(self, snapshot=None, *, include_paths=False):
        """One compatible sequence and optionally the folder selector, in a single read."""
        result = {"items": []}
        with self.review.read() as db:
            db.execute("BEGIN")
            if include_paths:
                paths = db.execute("""
                    SELECT MIN(id) AS series, path, MAX(id) AS latest FROM snapshots
                    WHERE platform = ? GROUP BY path, device, exclusions ORDER BY latest DESC
                """, (sys.platform,))
                result["paths"] = [{"series": row["series"], "path": display_text(row["path"])}
                                   for row in paths]
                if snapshot is None and result["paths"]:
                    snapshot = result["paths"][0]["series"]
            if snapshot is None:
                return result
            rows = db.execute("""
                SELECT id, path, title, measured_at, allocated, logical, files, folders, unavailable
                FROM snapshots WHERE platform = ? AND (path, device, exclusions) = (
                    SELECT path, device, exclusions FROM snapshots WHERE id = ? AND platform = ?
                ) ORDER BY id DESC
            """, (sys.platform, snapshot, sys.platform)).fetchall()
            if rows:
                path = display_text(rows[0]["path"])
                result["items"] = [{**dict(row), "path": path, "series": rows[-1]["id"]} for row in rows]
            return result

    @staticmethod
    def same_folder(info, identity):
        if identity is None:
            return False
        device, inode, created = identity
        # The creation time replaces the device number only for a renumbered volume. On macOS, setting
        # an older modification time also moves the creation time back.
        birth = getattr(info, "st_birthtime", None)
        return info.st_ino == inode and (info.st_dev == device or (birth is not None and birth == created))

    @staticmethod
    def series_device(db, info, path, exclusions):
        """Keep the device number of the existing series if the same folder is now on a renumbered volume."""
        birth = getattr(info, "st_birthtime", None)
        row = db.execute("""
            SELECT s.device FROM store.snapshots s
            JOIN store.snapshot_entries e ON e.snapshot_id = s.id AND e.path = s.path
            WHERE s.platform = ? AND s.path = ? AND s.exclusions = ? AND e.created = ?
            ORDER BY s.device = ? DESC, s.id DESC LIMIT 1
        """, (sys.platform, path, exclusions, birth, str(info.st_dev))).fetchone()
        return row[0] if row else str(info.st_dev)

    def capture(self, options, title, *, progress, cancelled, begin_publish=None):
        root = os.fspath(options.root)
        info = filesystem.metadata(root)
        # A linked parent is valid only when it still leads to the indexed directory.
        indirect = os.path.normcase(os.path.realpath(root)) != os.path.normcase(root)
        if not stat.S_ISDIR(info.st_mode) or (indirect and not self.same_folder(info, options.snapshot_identity)):
            raise ValueError("The folder is unavailable or its path changed.")
        # SQLite scratch database can spill to disk. Only publish after the traversal completes.
        with self.review.connect():
            pass
        with closing(sqlite3.connect("", uri=True)) as db, db:
            db.executescript(SCHEMA)
            db.execute("ATTACH DATABASE ? AS store", (self.review.uri("rw"),))
            validate_store(db, "store")
            db.set_progress_handler(cancelled, 1000)
            destination = options.db.parent.resolve() / options.db.name
            scanner = Scanner(db, root, destination, options, info.st_dev, progress, snapshot=True)
            root_id = scanner.scan(info)
            allocated, logical, files, skipped, error = db.execute(
                "SELECT size_total, apparent_total, file_count, skip_reason, error FROM nodes WHERE id = ?", (root_id,)
            ).fetchone()
            if skipped or cancelled():
                raise InterruptedError("The measurement did not finish.")
            if error and scanner.indexed == 1:
                raise OSError(error)
            folders, unavailable = db.execute("""
                SELECT SUM(type IN ('dir','bundle') AND parent_id IS NOT NULL),
                       SUM(error IS NOT NULL OR skip_reason IS NOT NULL) FROM nodes
            """).fetchone()
            measured_at = time.time()
            path, exclusions = sqlite_text(root), repr(sorted(options.exclude))
            device = self.series_device(db, info, path, exclusions)
            row = db.execute("""
                INSERT INTO store.snapshots
                (path, title, measured_at, platform, device, exclusions, allocated, logical, files, folders, unavailable)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (path, title, measured_at, sys.platform, device, exclusions,
                  allocated, logical, files, folders, unavailable))
            key = row.lastrowid
            # Keep the spelling used by the traversal. The link may be gone
            # or point elsewhere by the time the snapshots are compared.
            output = sqlite_text(scanner.output_path) if scanner.output_path is not None else None
            db.execute("INSERT INTO store.snapshot_output(snapshot_id, path) VALUES (?, ?)", (key, output))
            query = snapshot_query("main", "nodes", SCHEMA_VERSION)
            db.execute("INSERT INTO store.snapshot_entries SELECT ?, * FROM (" + query + ")", (key,))
            if device != str(info.st_dev):
                db.execute(f"""UPDATE store.snapshot_entries SET move_key = {renumber("move_key", {info.st_dev: device})}
                               WHERE snapshot_id = ? AND move_key IS NOT NULL""", (key,))
            # The scratch database and attached store are still in one transaction.
            if begin_publish is not None:
                begin_publish()
            return {"snapshot_id": key, "scanned_at": measured_at}

    def compare(self, before, after, **filters):
        # Share the last pair across pages, filters and drill-downs. No connection to the
        # review store remains open while the user is browsing the comparison.
        with self.lock:
            if self.cached_pair != (before, after):
                self._build(before, after)
            return change_page(self.cache, self.meta, **filters)

    def _build(self, before, after):
        with self.review.read() as db:
            rows = db.execute("""
                SELECT path, platform, device, exclusions, measured_at FROM snapshots
                WHERE id IN (?, ?) AND platform = ? ORDER BY id
            """, (before, after, sys.platform)).fetchall()
            if before >= after or len(rows) != 2 or rows[0][:4] != rows[1][:4]:
                raise ValueError("The snapshots are not comparable.")
            output = db.execute("SELECT path FROM snapshot_output WHERE snapshot_id = ?", (after,)).fetchone()
            if output is None:  # Older snapshots did not record the storage directory.
                output_path = str(self.review.path.absolute().parent)
            else:
                output_path = os.fsdecode(output["path"]) if output["path"] is not None else None
        scratch = sqlite3.connect("", uri=True, check_same_thread=False)
        scratch.row_factory = sqlite3.Row
        try:
            scratch.execute("ATTACH DATABASE ? AS store", (self.review.uri("ro"),))
            select = """SELECT path, type, allocated, logical, created, modified, mode, uid, gid,
                               flags, hidden, error, skipped, move_key
                        FROM store.snapshot_entries WHERE snapshot_id = """
            meta = {"platform": sys.platform, "root": os.fsdecode(rows[0]["path"])}
            with scratch:
                scratch.execute(DIFF_TABLE)
                scratch.executemany(ADD_CHANGE, changes(scratch, select + str(before), select + str(after),
                                                       meta, meta, os.path, output_path=output_path))
                pair_moves(scratch)
                counts = dict(scratch.execute("""
                    SELECT status, COUNT(*) FROM scan_changes
                    WHERE type != 'dir' OR status = 'unavailable' GROUP BY status
                """))
                meta["history"] = {"status": "ready", "before": rows[0]["measured_at"],
                                   "after": rows[1]["measured_at"], "counts": counts,
                                   "coverage": counts.get("unavailable", 0)}
            scratch.execute("DETACH DATABASE store")
        except Exception:
            scratch.close()
            raise
        if self.cache is not None:
            self.cache.close()
        self.cache, self.meta, self.cached_pair = scratch, meta, (before, after)

    def close(self):
        with self.lock:
            if self.cache is not None:
                self.cache.close()
                self.cache = self.cached_pair = None
