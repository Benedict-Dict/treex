"""Persistent review items and free-space measurements for one Treex index."""

import json
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from functools import cache
from pathlib import Path

from treex.indexing.models import STATE_SUFFIX
from treex.indexing.paths import sqlite_uri
from treex.platforms import filesystem


SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT, path BLOB NOT NULL, title TEXT NOT NULL, measured_at REAL NOT NULL,
    platform TEXT NOT NULL, device TEXT NOT NULL, exclusions TEXT NOT NULL, allocated INTEGER NOT NULL,
    logical INTEGER, files INTEGER NOT NULL, folders INTEGER NOT NULL, unavailable INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_series ON snapshots (platform, path, device, exclusions);
CREATE TABLE IF NOT EXISTS snapshot_output (
    snapshot_id INTEGER PRIMARY KEY REFERENCES snapshots(id), path BLOB
);
CREATE TABLE IF NOT EXISTS snapshot_entries (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id), path BLOB NOT NULL, type TEXT NOT NULL,
    allocated INTEGER, logical INTEGER, created REAL, modified REAL, mode INTEGER, uid INTEGER, gid INTEGER,
    flags INTEGER, hidden INTEGER, error TEXT, skipped TEXT, move_key TEXT,
    PRIMARY KEY (snapshot_id, path)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS review_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path BLOB NOT NULL UNIQUE,
    type TEXT NOT NULL,
    added_at REAL NOT NULL,
    size INTEGER,
    file_count INTEGER,
    fingerprint TEXT
);
CREATE TABLE IF NOT EXISTS review_checks (
    item_id INTEGER PRIMARY KEY REFERENCES review_items(id),
    indexed_at REAL, checked_at REAL, state TEXT, checked_size INTEGER
);
CREATE TABLE IF NOT EXISTS review_partial (
    item_id INTEGER PRIMARY KEY REFERENCES review_items(id)
);
CREATE TABLE IF NOT EXISTS space_measurement (
    slot INTEGER PRIMARY KEY CHECK (slot = 1),
    id TEXT NOT NULL,
    before_sample TEXT NOT NULL,
    after_sample TEXT,
    after_at REAL
);
"""


def table_columns(db, schema, table):
    return [tuple(row) for row in db.execute(f"PRAGMA {schema}.table_xinfo({table})")]


@cache
def review_schema():
    # Older stores have no application ID. Derive their table signatures from the current DDL.
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA)
        objects = db.execute("SELECT name, type, sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'")
        return {name: (kind, sql, table_columns(db, "main", name) if kind == "table" else None)
                for name, kind, sql in objects}


def validate_store(db, schema="main"):
    expected = review_schema()
    objects = db.execute(f"SELECT name, type FROM {schema}.sqlite_master WHERE name NOT GLOB 'sqlite_*'")
    present = set()
    for name, kind in objects:
        if name not in expected or kind != expected[name][0]:
            raise sqlite3.DatabaseError("Unexpected object in Treex review store")
        if kind == "table" and table_columns(db, schema, name) != expected[name][2]:
            raise sqlite3.DatabaseError("Unexpected columns in Treex review store")
        present.add(name)
    if "review_items" not in present or db.execute(f"PRAGMA {schema}.application_id").fetchone()[0]:
        raise sqlite3.DatabaseError("Not a Treex review store")
    unique_path = db.execute("""
        SELECT 1 FROM pragma_index_list('review_items', ?) AS idx
        JOIN pragma_index_info(idx.name, ?) AS col
        WHERE idx."unique" = 1 AND idx.partial = 0
        GROUP BY idx.name HAVING COUNT(*) = 1 AND MIN(col.name) = 'path'
    """, (schema, schema)).fetchone()
    if not unique_path:
        raise sqlite3.DatabaseError("Expected unique review paths")
    return present


class ReviewStore:
    def __init__(self, path):
        self.path = path.with_name(path.name + STATE_SUFFIX)

    def uri(self, mode):
        return sqlite_uri(self.path.absolute(), mode)

    def exists(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(info.st_mode):
            raise sqlite3.DatabaseError("Expected a regular review store file")
        return True

    @contextmanager
    def read(self):
        present = self.exists()
        with closing(sqlite3.connect(self.uri("ro") if present else ":memory:", uri=True)) as db:
            db.row_factory = sqlite3.Row
            objects = validate_store(db) if present else set()
            # Supply missing legacy tables only for this connection.
            for name, (kind, sql, _) in review_schema().items():
                if kind == "table" and name not in objects:
                    db.execute(sql.replace("CREATE TABLE", "CREATE TEMP TABLE", 1))
            db.execute("PRAGMA query_only = ON")
            yield db

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Publish a complete schema without overwriting a file created by another writer.
        prefix = "." + self.path.name.removesuffix(STATE_SUFFIX) + ".treex-"
        fd, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=prefix)
        os.close(fd)
        try:
            with closing(sqlite3.connect(temporary)) as db:
                db.executescript(SCHEMA)
            try:
                filesystem.publish_new(temporary, self.path)
            except FileExistsError:
                self.exists()
        finally:
            Path(temporary).unlink(missing_ok=True)

    @contextmanager
    def connect(self):
        if not self.exists():
            self.initialize()
        with closing(sqlite3.connect(self.uri("rw"), uri=True)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            objects = validate_store(db)
            for name, (_, sql, _) in review_schema().items():
                if name not in objects:
                    db.execute(sql)
            yield db

    def add(self, path, kind, size, file_count, fingerprint, indexed_at, *, partial=False):
        with self.connect() as db:
            result = db.execute("""
                INSERT INTO review_items (path, type, added_at, size, file_count, fingerprint)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(path) DO NOTHING
            """, (path, kind, time.time(), size, file_count, json.dumps(fingerprint)))
            if result.rowcount:
                db.execute("INSERT INTO review_checks(item_id, indexed_at) VALUES (?, ?)",
                           (result.lastrowid, indexed_at))
                if partial:
                    db.execute("INSERT INTO review_partial VALUES (?)", (result.lastrowid,))
            return bool(result.rowcount)

    def remove(self, item_id):
        with self.connect() as db:
            db.execute("DELETE FROM review_partial WHERE item_id = ?", (item_id,))
            db.execute("DELETE FROM review_checks WHERE item_id = ?", (item_id,))
            db.execute("DELETE FROM review_items WHERE id = ?", (item_id,))

    def items(self, limit, offset):
        with self.read() as db:
            return db.execute("""
                SELECT r.*, r.id IN review_partial AS partial, c.indexed_at, c.checked_at, c.state, c.checked_size,
                       s.id AS snapshot, s.measured_at, s.allocated, s.unavailable
                FROM review_items r LEFT JOIN review_checks c ON c.item_id = r.id
                LEFT JOIN snapshots s ON s.id = (
                    SELECT MAX(id) FROM snapshots WHERE path = r.path AND platform = ?
                )
                ORDER BY r.id DESC LIMIT ? OFFSET ?
            """, (sys.platform, limit, offset)).fetchall()

    def check_paths(self, filesystem):
        # A check covers the entire saved list, regardless of UI pagination.
        with self.read() as db:
            rows = db.execute("SELECT id, path, type, fingerprint, size FROM review_items").fetchall()
        checks = []
        for row in rows:
            state, current, size = inspect_path(row["path"], filesystem)
            checked_at = time.time()
            folder = row["type"] in ("dir", "bundle")
            if folder:
                size = None  # The directory entry says nothing about the size of its subtree.
            if state == "available":
                before = json.loads(row["fingerprint"])
                # A volume can get another device number after a restart, so only the rest identifies the item.
                if before is not None and (any(
                    old is not None and old != new for old, new in zip(before[1:], current[1:])
                ) or (size is not None and row["size"] is not None and size != row["size"])):
                    state = "changed"
                elif not folder and before is not None:
                    state = "unchanged"
            checks.append((checked_at, state, size, row["id"]))
        if not checks:
            return {"checked": 0}
        with self.connect() as db:
            db.executemany("""
                INSERT INTO review_checks (checked_at, state, checked_size, item_id)
                SELECT ?, ?, ?, id FROM review_items WHERE id = ?
                ON CONFLICT(item_id) DO UPDATE SET checked_at = excluded.checked_at,
                    state = excluded.state, checked_size = excluded.checked_size
                WHERE checked_at IS NULL OR checked_at <= excluded.checked_at
            """, checks)
        return {"checked": len(checks)}

    def measurement(self):
        with self.read() as db:
            return self.read_measurement(db)

    @staticmethod
    def read_measurement(db):
        row = db.execute("SELECT id, before_sample, after_sample FROM space_measurement WHERE slot = 1").fetchone()
        if row is None:
            return None
        return {
            "id": row["id"], "before": json.loads(row["before_sample"]),
            "after": json.loads(row["after_sample"]) if row["after_sample"] is not None else None,
        }

    def start_measurement(self, sample):
        measurement_id = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("""
                INSERT INTO space_measurement (slot, id, before_sample) VALUES (1, ?, ?)
                ON CONFLICT(slot) DO UPDATE SET id = excluded.id, before_sample = excluded.before_sample,
                                                after_sample = NULL, after_at = NULL
            """, (measurement_id, json.dumps(sample)))
        return {"id": measurement_id, "before": sample, "after": None}

    def compare_measurement(self, measurement_id, sample):
        with self.connect() as db:
            db.execute("""
                UPDATE space_measurement SET after_sample = ?, after_at = ?
                WHERE slot = 1 AND id = ? AND (after_at IS NULL OR after_at <= ?)
            """, (json.dumps(sample), sample["at"], measurement_id, sample["at"]))
            current = self.read_measurement(db)
            return current if current and current["id"] == measurement_id else None


def inspect_path(path, filesystem):
    try:
        info = filesystem.metadata(os.fsdecode(path))
    except (FileNotFoundError, NotADirectoryError):
        return "missing", None, None
    except OSError:
        return "unavailable", None, None
    # Exclude access time: using a file should not mark it as changed.
    fingerprint = [str(info.st_dev), str(info.st_ino), getattr(info, "st_birthtime", None),
                   info.st_mtime, info.st_size, info.st_mode, getattr(info, "st_flags", None),
                   getattr(info, "st_uid", None), getattr(info, "st_gid", None)]
    unknown = stat.S_ISDIR(info.st_mode) or getattr(info, "skip_reason", None)
    return "available", fingerprint, None if unknown else filesystem.allocated_size(info)


def space_locations(paths):
    for label, path in paths:
        capacity_path = "/System/Volumes/Data" if sys.platform == "darwin" and path == "/" else path
        yield label, capacity_path if os.path.isdir(capacity_path) else path


def sample_space(locations, filesystem):
    samples = []
    for label, path in locations:
        volume = {"path": label, "location": path, "device": None, "used": None, "free": None, "total": None}
        try:
            actual_path = os.path.realpath(path)
            device = filesystem.metadata(actual_path).st_dev
            usage = shutil.disk_usage(path)
            if filesystem.metadata(actual_path).st_dev == device:
                volume.update(device=str(device), used=usage.used, free=usage.free, total=usage.total)
        except OSError:
            pass
        samples.append(volume)
    return {"at": time.time(), "volumes": samples}
