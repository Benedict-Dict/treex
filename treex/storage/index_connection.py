"""Read-only SQLite connections and caches keyed by index generation."""

import sqlite3
import sys
import threading
from collections import OrderedDict
from contextlib import closing, contextmanager, nullcontext
from functools import cached_property

from treex.indexing.paths import readonly_uri
from treex.indexing.schema import APPLICATION_ID, SCHEMA_VERSION

MAX_INTEGER = 2**63 - 1


class APIError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


class IndexConnection(sqlite3.Connection):
    """Read-only queries and pagination totals for one immutable generation."""

    @cached_property
    def full_index_date(self):
        row = self.execute("SELECT value FROM meta WHERE key = 'full_scanned_at'").fetchone()
        return float(row[0]) if row else float(self.generation) if self.generation else None

    @cached_property
    def partial_folders(self):
        return self.index.partial_folders(self, self.generation)

    def annotate(self, item):
        if item.get("type") in ("dir", "bundle") and item["id"] in self.partial_folders:
            item["partial"] = True
        return item

    def remaining(self, offset, rows, matching, subset, values, reveal):
        key = self.generation, subset, tuple(values), reveal
        after = offset + len(rows)
        cached = self.index.tree_tail(key, after)
        if cached is not None:
            return cached
        total = self.index.tree_tail(key, offset)
        if total is None:
            total = self._measure_tail(offset, matching, subset, values, reveal)
            self.index.tree_tail(key, offset, total)
        count, size, incomplete = total
        for row in rows:
            # Search can pin a result before its page is loaded. It is already
            # excluded from the aggregate, but still occupies its original offset.
            if row["id"] == reveal:
                continue
            count -= 1
            size -= row["size_total"] or 0
            incomplete -= int(row["error"] is not None or row["skip_reason"] is not None
                              or row["id"] in self.partial_folders)
        result = count, size, incomplete
        self.index.tree_tail(key, after, result)
        return result

    def _measure_tail(self, offset, matching, subset, values, reveal):
        # Only an arbitrary jump needs an ordered suffix. The first page can
        # aggregate directly over the covering index, without sorting.
        source = f"nodes WHERE {matching}"
        args = values.copy()
        if offset:
            source = (f"(SELECT id, type, size_total, error, skip_reason FROM nodes "
                      f"WHERE {subset} LIMIT -1 OFFSET ?) WHERE 1")
            args.append(offset)
        if reveal is not None:
            source += " AND id != ?"
            args.append(reveal)
        gap = "error IS NOT NULL OR skip_reason IS NOT NULL"
        if values[0] in self.partial_folders:
            self.create_function("partial_folder", 1, self.partial_folders.__contains__)
            gap += " OR CASE WHEN type IN ('dir','bundle') THEN partial_folder(id) ELSE 0 END"
        try:
            return tuple(self.execute(
                f"SELECT COUNT(*), COALESCE(SUM(size_total), 0), COALESCE(SUM({gap}), 0) FROM {source}", args,
            ).fetchone())
        except sqlite3.OperationalError as error:
            if "integer overflow" not in str(error):
                raise
            # Hard links can make the sum of children exceed SQLite's integer
            # range even when both the parent and the remaining page fit.
            count = size = incomplete = 0
            for value, partial in self.execute(f"SELECT size_total, {gap} FROM {source}", args):
                count += 1
                size += value or 0
                incomplete += partial
            return count, size, incomplete


class IndexDatabase:
    """Share publication locking and cached page totals across readers of one file."""

    def __init__(self, path):
        self.path = path.expanduser().absolute()
        self._tails = OrderedDict()
        self._tails_lock = threading.Lock()
        self._coverage = None
        self._coverage_lock = threading.Lock()
        # SQLite on Windows holds the file open without sharing deletion.
        self.publish_lock = threading.Lock() if sys.platform == "win32" else nullcontext()

    def tree_tail(self, key, offset, result=None):
        # Checkpoints contain only three integers. No open database or node references.
        if key[0] is None:
            return None
        with self._tails_lock:
            address = key, offset
            if result is None:
                result = self._tails.get(address)
                if result is None:
                    return None
            self._tails[address] = result
            self._tails.move_to_end(address)
            if len(self._tails) > 512:
                self._tails.popitem(last=False)
            return result

    def partial_folders(self, db, generation):
        # Traverse only ancestors of recorded gaps, including hidden descendants.
        # Older indexes lack nodes_gaps, so reuse the result across their pages too.
        with self._coverage_lock:
            if generation is not None and self._coverage and self._coverage[0] == generation:
                return self._coverage[1]
            folders = frozenset(row[0] for row in db.execute("""
                WITH RECURSIVE partial(id) AS (
                    SELECT parent_id FROM nodes WHERE error IS NOT NULL OR skip_reason IS NOT NULL
                    UNION
                    SELECT n.parent_id FROM nodes n JOIN partial p ON n.id = p.id
                    WHERE n.parent_id IS NOT NULL
                ) SELECT id FROM partial WHERE id IS NOT NULL
            """))
            self._coverage = generation, folders
            return folders

    @contextmanager
    def connect(self, generation=None):
        try:
            uri = readonly_uri(self.path)
            with self.publish_lock, closing(sqlite3.connect(uri, uri=True, factory=IndexConnection)) as db:
                db.row_factory = sqlite3.Row
                if (
                    db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                    or db.execute("PRAGMA user_version").fetchone()[0] not in range(1, SCHEMA_VERSION + 1)
                ):
                    raise APIError(503, "unsupported_index", "A Treex index of a supported version is required.")
                row = db.execute("SELECT value FROM meta WHERE key = 'scanned_at'").fetchone()
                if generation is not None:
                    try:
                        matches = row is not None and float(generation) == float(row[0])
                    except ValueError:
                        matches = False
                    if not matches:
                        raise APIError(409, "index_changed", "The index version changed.")
                db.index = self
                db.generation = row[0] if row else None
                yield db
        except sqlite3.Error as error:
            if not self.path.exists():
                raise APIError(404, "index_missing", "There is no index yet. Start a scan.") from error
            raise APIError(503, "index_unavailable", "Could not read the Treex index.") from error
