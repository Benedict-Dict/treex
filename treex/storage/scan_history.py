"""Compare two complete Treex indexes using filesystem metadata only."""

import json
import ntpath
import os
import posixpath
from typing import NamedTuple

from treex.indexing.devices import has_device, renumber
from treex.indexing.paths import sqlite_text


class Entry(NamedTuple):
    path: str | bytes
    type: str
    allocated: int | None
    logical: int | None
    created: float | None
    modified: float | None
    mode: int | None
    uid: int | None
    gid: int | None
    flags: int | None
    hidden: int
    error: str | None
    skipped: str | None
    move_key: str | None


DIFF_TABLE = """
CREATE TABLE scan_changes (
    id INTEGER PRIMARY KEY,
    path BLOB NOT NULL,
    old_path BLOB,
    type TEXT NOT NULL,
    old_type TEXT,
    status TEXT NOT NULL,
    allocated_before INTEGER,
    allocated_after INTEGER,
    logical_before INTEGER,
    logical_after INTEGER,
    modified_before REAL,
    modified_after REAL,
    reason TEXT,
    move_key TEXT
)
"""
ADD_CHANGE = """
INSERT INTO scan_changes (
    path, old_path, type, old_type, status, allocated_before, allocated_after,
    logical_before, logical_after, modified_before, modified_after, reason, move_key
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def snapshot_query(schema, table, version):
    if table == "full_scan_baseline":
        return f"SELECT * FROM {schema}.{table}"
    move_key = "move_key" if version >= 5 else "NULL AS move_key"
    return (
        "SELECT path, type, size_total AS allocated, apparent_total AS logical, created, modified, mode, uid, gid, "
        f"flags, is_hidden AS hidden, error, skip_reason AS skipped, {move_key} FROM {schema}.nodes"
    )


def preserve_full_scan(db):
    """Keep the original complete scan before retrying an individual branch."""
    meta = read_meta(db, "main")
    if meta.get("full_scanned_at") and meta["full_scanned_at"] == meta["scanned_at"]:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        db.execute("CREATE TABLE full_scan_baseline AS " + snapshot_query("main", "nodes", version))
        if "scan_mounts" not in meta and meta["platform"] == "win32" and meta["root"] == "::computer::":
            db.execute("INSERT INTO meta VALUES (?, ?)", ("scan_mounts", json.dumps(legacy_windows_mounts(db, meta, "main"))))


def read_meta(db, schema):
    return {key: json.loads(value) for key, value in db.execute(f"SELECT key, value FROM {schema}.meta")}


def scope(meta):
    paths = ntpath if meta["platform"] == "win32" else posixpath
    root = paths.normpath(meta["root"])
    excluded = {paths.normcase(paths.normpath(paths.join(root, item))) for item in meta.get("exclude", [])}
    return (meta["platform"], root, excluded, bool(meta.get("cross_devices")),
            bool(meta.get("include_volumes")), bool(meta.get("follow_bundles")))


def previous_scan(db, meta, uri):
    info = {"status": "baseline", "after": meta["full_scanned_at"]}
    if uri is None:
        return info, None, None
    db.execute("ATTACH DATABASE ? AS prior", (uri,))
    prior = read_meta(db, "prior")
    previous_generation = prior["scanned_at"]
    initial = prior.get("full_scanned_at")
    version = db.execute("PRAGMA prior.user_version").fetchone()[0]
    if initial is None or version < 4:
        return info, previous_generation, None
    if scope(prior) != scope(meta):
        return {**info, "status": "scope_changed"}, previous_generation, None
    table = "nodes" if initial == previous_generation else "full_scan_baseline"
    if table == "full_scan_baseline" and not db.execute(
        "SELECT 1 FROM prior.sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone():
        return info, previous_generation, None
    info.update(status="ready", before=initial)
    return info, previous_generation, snapshot_query("prior", table, version)


def ancestors(path, paths):
    while True:
        parent = paths.dirname(path)
        if not parent or parent == path:
            return
        yield parent
        path = parent


def within(path, roots, paths):
    return bool(roots) and (path in roots or any(parent in roots for parent in ancestors(path, paths)))


def scan_coverage(db, select):
    # Repeated directory errors can leave different portions of the tree readable.
    # A change in those partial totals is a coverage gap, not a parent size delta.
    return {
        os.fsdecode(path): (path, kind, "scan_error" if error else skipped,
                            (allocated, logical) if error and kind in ("dir", "bundle") else None)
        for path, kind, error, skipped, allocated, logical in db.execute(
            f"SELECT path, type, error, skipped, allocated, logical FROM ({select}) "
            "WHERE error IS NOT NULL OR skipped IS NOT NULL"
        )
    }


def legacy_windows_mounts(db, meta, schema):
    return [list(row) for row in db.execute(f"""
        SELECT n.path, i.device FROM {schema}.nodes n
        LEFT JOIN {schema}.entry_identities i ON i.node_id = n.id AND i.kind = 'dir'
        WHERE n.parent_id = ?
    """, (meta["root_id"],))]


def coverage_changes(db, prior, current, paths, before, after):
    old = scan_coverage(db, before)
    new = scan_coverage(db, after)
    mounts = set()
    if "scan_mounts" not in prior and prior["platform"] == "win32" and prior["root"] == "::computer::":
        prior["scan_mounts"] = legacy_windows_mounts(db, prior, "prior")
    if "scan_mounts" in prior:
        old_mounts, new_mounts = dict(prior["scan_mounts"]), dict(current["scan_mounts"])
        # A Windows drive letter can be reused. Paths on a different volume have no previous version.
        mounts = {path for path in old_mounts.keys() | new_mounts.keys()
                  if old_mounts.get(path) != new_mounts.get(path)}
    for path in mounts:
        raw = os.fsencode(path) if any(0xDC80 <= ord(character) <= 0xDCFF for character in path) else path
        old[path] = new[path] = (raw, "dir", "volume_changed", None)
    changed = {path for path in old.keys() | new.keys() if old.get(path) != new.get(path) or path in mounts}
    return old, new, mounts, changed


def merge_entries(db, previous, current):
    """SQLite's BINARY order sorts TEXT before BLOB. Both cursors use the same path ordering."""
    old = iter(db.execute(previous + " ORDER BY path"))
    new = iter(db.execute(current + " ORDER BY path"))
    left, right = next(old, None), next(new, None)
    while left is not None or right is not None:
        if left is not None and right is not None and left[0] == right[0]:
            if left[1:-1] != right[1:-1]:
                yield Entry(*left), Entry(*right)
            left, right = next(old, None), next(new, None)
        elif right is None or (left is not None and (isinstance(left[0], bytes), left[0])
                               < (isinstance(right[0], bytes), right[0])):
            yield Entry(*left), None
            left = next(old, None)
        else:
            yield None, Entry(*right)
            right = next(new, None)


def change_row(left, right):
    entry = right or left
    status = "added" if left is None else "removed" if right is None else "modified"
    return (entry.path, None, entry.type, left.type if left else None, status,
            left.allocated if left else None, right.allocated if right else None,
            left.logical if left else None, right.logical if right else None,
            left.modified if left else None, right.modified if right else None, None,
            entry.move_key if status in ("added", "removed") else None)


def changes(db, before, after, prior, current, paths, *, output_path=None):
    old, new, mounts, changed = coverage_changes(db, prior, current, paths, before, after)
    # A parent can sort before the evidence of a partial read. Buffer only
    # changed ancestors of gaps, keeping the rest of the comparison streaming.
    candidates = {parent for path in old.keys() | new.keys() for parent in ancestors(path, paths)}
    pending = []
    for left, right in merge_entries(db, before, after):
        entry = right or left
        path = os.fsdecode(entry.path)
        if path == "::computer::":
            continue
        if within(path, mounts, paths) or (left and (left.error or left.skipped)) or (right and (right.error or right.skipped)):
            continue
        if left is None or right is None:
            blocked = old if left is None else new
            if blocked:
                # Different visible names can have identical partial totals but
                # different hard links outside the unreadable folder.
                gap = next((p for p in ancestors(path, paths) if p in blocked), None)
                if gap is not None:
                    changed.add(gap)
                    continue
        if entry.type in ("dir", "bundle") and (path in candidates or path == output_path):
            pending.append((path, left, right))
            continue
        yield change_row(left, right)

    for path in sorted(changed):
        raw, kind, reason, _ = new.get(path) or old[path]
        yield (raw, None, kind, None, "unavailable", None, None, None, None, None, None, reason, None)
    uncertain = {parent for path in changed for parent in ancestors(path, paths)}
    for path, left, right in pending:
        if path in uncertain:
            if not left or not right:
                continue
            # The directory's own metadata is independent of its subtree totals.
            left = left._replace(allocated=None, logical=None)
            right = right._replace(allocated=None, logical=None)
            if left == right:
                continue
        # Publishing SQLite files changes their parent directory's mtime on every scan.
        if path == output_path and left and right and left._replace(modified=right.modified) == right:
            continue
        yield change_row(left, right)


def pair_moves(db):
    pairs = db.execute("""
        SELECT MAX(CASE WHEN status = 'added' THEN id END), MAX(CASE WHEN status = 'removed' THEN id END)
        FROM scan_changes WHERE move_key IS NOT NULL GROUP BY move_key
        HAVING COUNT(*) = 2 AND MIN(status) = 'added' AND MAX(status) = 'removed'
    """).fetchall()
    for added, removed in pairs:
        db.execute("""
            UPDATE scan_changes SET status = 'moved', (old_path,old_type,allocated_before,logical_before,modified_before) =
                (SELECT path,type,allocated_before,logical_before,modified_before FROM scan_changes WHERE id = ?)
            WHERE id = ?
        """, (removed, added))
        db.execute("DELETE FROM scan_changes WHERE id = ?", (removed,))


def renumbered_devices(db, prior, current):
    """Match the old and new device numbers of volumes that both scans identified as the same."""
    known = [str(row[0]) for row in db.execute("""
        WITH RECURSIVE devices(device) AS (
            SELECT MIN(device) FROM prior.entry_identities WHERE kind = 'dir'
            UNION ALL
            SELECT (SELECT MIN(device) FROM prior.entry_identities WHERE kind = 'dir' AND device > d.device)
            FROM devices d WHERE d.device IS NOT NULL
        ) SELECT device FROM devices WHERE device IS NOT NULL
    """)]
    if all(has_device(db, "main", device) for device in known):
        return {}
    mounts, result = dict(current.get("scan_mounts", [])), {}
    for path, identity in prior.get("scan_mounts", []):
        if mounts.get(path) != identity:
            continue
        old, new = (db.execute(f"""
            SELECT i.device FROM {schema}.nodes n JOIN {schema}.entry_identities i ON i.node_id = n.id AND i.kind = 'dir'
            WHERE n.path = ?
        """, (sqlite_text(path),)).fetchone() for schema in ("prior", "main"))
        if old and new and old[0] != new[0]:
            result[old[0]] = new[0]
    return result


def build_comparison(db, meta, uri, comparing, *, output_path=None):
    history, generation, before = previous_scan(db, meta, uri)
    if before is None:
        return history, generation
    comparing()
    prior = read_meta(db, "prior")
    version = db.execute("PRAGMA main.user_version").fetchone()[0]
    after = snapshot_query("main", "nodes", version)
    devices = renumbered_devices(db, prior, meta)
    if devices:
        fields = ", ".join(Entry._fields[:-1])
        before = f"SELECT {fields}, {renumber('move_key', devices)} AS move_key FROM ({before})"
    paths = ntpath if meta["platform"] == "win32" else posixpath
    db.execute(DIFF_TABLE)
    db.executemany(ADD_CHANGE, changes(db, before, after, prior, meta, paths, output_path=output_path))
    pair_moves(db)
    db.execute("CREATE INDEX changes_type ON scan_changes (type, status)")
    previous_history = prior.get("history", {})
    if not db.execute("SELECT 1 FROM scan_changes LIMIT 1").fetchone():
        history.update(empty=True, counts={}, coverage=0)
        if previous_history.get("status") == "ready":
            # Keep one nonempty report. Its rows are only exposed on explicit selection.
            previous = previous_history.get("previous", previous_history)
            if db.execute("INSERT INTO scan_changes SELECT * FROM prior.scan_changes").rowcount:
                history["previous"] = {k: v for k, v in previous.items() if k != "latest_empty_at"}
        return history, generation
    history["counts"] = dict(db.execute("SELECT status, COUNT(*) FROM scan_changes WHERE type != 'dir' "
                                         "OR status = 'unavailable' GROUP BY status"))
    history["coverage"] = db.execute("SELECT COUNT(*) FROM scan_changes WHERE status = 'unavailable'").fetchone()[0]
    return history, generation


def normalize_history(meta):
    history = meta.get("history", {})
    if "latest_empty_at" in history:
        # Legacy indexes did not retain the start time of the latest empty comparison.
        meta["history"] = {
            "status": "ready", "before": None, "after": history["latest_empty_at"],
            "counts": {}, "coverage": 0, "empty": True,
            "previous": {k: v for k, v in history.items() if k != "latest_empty_at"},
        }
    return meta


def change_page(db, meta, *, view, metric, status, folder, limit, offset, previous=False):
    history = meta.get("history", {"status": "baseline" if meta.get("full_scanned_at") else "missing",
                                   "after": meta.get("full_scanned_at")})
    if previous:
        history = history["previous"]
    result = {"history": history, "items": [], "next_offset": None, "folder": None}
    if history["status"] != "ready" or history.get("empty"):
        return result
    predicates = {
        "folders": "type = 'dir' AND status != 'unavailable'",
        "files": "type != 'dir' AND status != 'unavailable'",
        "coverage": "status = 'unavailable'",
    }
    filters, values = [predicates[view]], []
    if folder is not None:
        row = db.execute("SELECT id, path FROM scan_changes WHERE id = ? AND type = 'dir' AND status != 'unavailable'",
                         (folder,)).fetchone()
        if row is None:
            return result
        result["folder"] = dict(row)
        path = os.fsencode(row["path"])
        windows = meta["platform"] == "win32"
        prefix = path.rstrip(b"\\/" if windows else b"/") + (b"\\" if windows else b"/")
        filters.append("(substr(CAST(path AS BLOB), 1, ?) = ? OR substr(CAST(old_path AS BLOB), 1, ?) = ?)")
        values.extend((len(prefix), prefix, len(prefix), prefix))
    metric = "logical" if metric == "logical" else "allocated"
    delta = f"""CASE WHEN status = 'unavailable'
                    OR (status != 'added' AND {metric}_before IS NULL)
                    OR (status != 'removed' AND {metric}_after IS NULL)
                THEN NULL ELSE COALESCE({metric}_after, 0) - COALESCE({metric}_before, 0) END"""
    classified = """CASE WHEN status = 'modified' AND old_type = type
                    THEN CASE WHEN delta > 0 THEN 'grown' WHEN delta < 0 THEN 'shrunk' ELSE 'modified' END
                    ELSE status END"""
    filter_status = "WHERE status = ?" if status else ""
    if status:
        values.append(status)
    rows = db.execute(f"""
        WITH sized AS (
            SELECT id, path, old_path, type, old_type, status, reason,
                   allocated_before, allocated_after, logical_before, logical_after,
                   modified_before, modified_after, {delta} AS delta
            FROM scan_changes WHERE {" AND ".join(filters)}
        ), classified AS (
            SELECT id, path, old_path, type, old_type, reason,
                   allocated_before, allocated_after, logical_before, logical_after,
                   modified_before, modified_after, delta, {classified} AS status
            FROM sized
        )
        SELECT * FROM classified {filter_status}
        ORDER BY ABS(delta) DESC, id LIMIT ? OFFSET ?
    """, (*values, limit + 1, offset)).fetchall()
    result["items"] = [dict(row) for row in rows[:limit]]
    result["next_offset"] = offset + limit if len(rows) > limit else None
    return result
