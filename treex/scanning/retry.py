"""Replace one branch and reconcile ancestor totals and shared links."""

import json
import os
import sqlite3
import time
from contextlib import ExitStack, closing, contextmanager, nullcontext
from pathlib import Path

from treex.indexing.devices import update_devices
from treex.indexing.models import COMPUTER_ROOT
from treex.indexing.paths import access_error, readonly_uri
from treex.indexing.schema import HIDDEN_LINKS
from treex.indexing.traversal import Scanner
from treex.platforms import filesystem
from treex.storage.scan_history import preserve_full_scan

from .publication import check_cancelled, index_workfile, publish_index, scan_generation


def mark_branch(db, node_id):
    db.execute("""
        WITH RECURSIVE branch(id) AS (
            SELECT ?
            UNION ALL
            SELECT nodes.id FROM branch JOIN nodes ON nodes.parent_id = branch.id
        )
        INSERT INTO retry_nodes SELECT id FROM branch
    """, (node_id,))


def branch_links(db, column):
    db.execute(f"""
        INSERT INTO retry_links (device, inode, {column})
        SELECT e.device, e.inode, MAX(e.size)
        FROM retry_nodes AS r JOIN entry_identities AS e ON e.node_id = r.id
        WHERE e.kind = 'file'
        GROUP BY e.device, e.inode
        ON CONFLICT(device, inode) DO UPDATE SET {column} = excluded.{column}
    """)


def shared_link_deltas(db, parent_id):
    # A shared inode contributes only once to each ancestor. Walk the index
    # from matching names outside the retried branch up to their ancestors.
    return dict(db.execute("""
        WITH RECURSIVE locations(node_id, device, inode) AS (
            SELECT e.node_id, e.device, e.inode
            FROM retry_links AS r JOIN entry_identities AS e USING (device, inode)
            WHERE e.kind = 'file' AND r.new_size <> r.old_size
              AND e.node_id NOT IN (SELECT id FROM retry_nodes)
            UNION
            SELECT n.parent_id, l.device, l.inode
            FROM locations AS l JOIN nodes AS n ON n.id = l.node_id
            WHERE n.parent_id IS NOT NULL
        ), ancestors(id) AS (
            SELECT ? WHERE ? IS NOT NULL
            UNION ALL
            SELECT n.parent_id FROM ancestors AS a JOIN nodes AS n ON n.id = a.id
            WHERE n.parent_id IS NOT NULL
        )
        SELECT a.id, COALESCE(SUM(r.new_size - r.old_size), 0)
        FROM ancestors AS a
        LEFT JOIN locations AS l ON l.node_id = a.id
        LEFT JOIN retry_links AS r USING (device, inode)
        GROUP BY a.id
    """, (parent_id, parent_id)))


def resize_shared_links(db):
    # shared_link_deltas already removed the branch contribution at common
    # ancestors. Apply the newly measured inode size there via its outside names.
    db.execute("""
        CREATE TEMP TABLE resized_links AS
        SELECT e.node_id, e.device, e.inode, r.new_size, r.new_logical, r.new_size - e.size AS allocated,
               CASE WHEN n.type = 'file' THEN r.new_logical - n.apparent_size
                    ELSE COALESCE((r.new_logical - h.logical) * h.names, 0) END AS logical
        FROM retry_links r CROSS JOIN entry_identities e USING (device, inode)
        JOIN nodes n ON n.id = e.node_id
        LEFT JOIN hidden_links h ON h.node_id = e.node_id AND h.device = e.device AND h.inode = e.inode
        WHERE r.new_logical IS NOT NULL AND e.kind = 'file'
          AND e.node_id NOT IN (SELECT id FROM retry_nodes)
          AND (r.new_size <> e.size OR (n.type = 'file' AND r.new_logical <> n.apparent_size)
               OR r.new_logical <> h.logical)
    """)
    # Allocated bytes count once per inode in each subtree. Logical bytes
    # count once per indexed name, even if several names share a parent.
    db.execute("""
        CREATE TEMP TABLE resize_totals AS
        WITH RECURSIVE paths(id, device, inode, allocated, logical) AS (
            SELECT node_id, device, inode, allocated, logical FROM resized_links
            UNION ALL
            SELECT n.parent_id, p.device, p.inode, p.allocated, p.logical
            FROM paths p JOIN nodes n ON n.id = p.id WHERE n.parent_id IS NOT NULL
        ), per_inode AS (
            SELECT id, device, inode, MAX(allocated) AS allocated, SUM(logical) AS logical
            FROM paths GROUP BY id, device, inode
        )
        SELECT id, SUM(allocated) AS allocated, SUM(logical) AS logical FROM per_inode GROUP BY id
    """)
    db.execute("""
        UPDATE nodes SET size_total = size_total + t.allocated, apparent_total = apparent_total + t.logical,
                         size_own = size_own + CASE WHEN type = 'file' THEN t.allocated ELSE 0 END,
                         apparent_size = apparent_size + CASE WHEN type = 'file' THEN t.logical ELSE 0 END
        FROM resize_totals t WHERE nodes.id = t.id
    """)
    db.execute("""
        UPDATE entry_identities AS e SET size = r.new_size FROM resized_links r
        WHERE e.node_id = r.node_id AND e.kind = 'file' AND e.device = r.device AND e.inode = r.inode
    """)
    db.execute("""
        UPDATE hidden_links AS h SET logical = r.new_logical FROM resized_links r
        WHERE h.node_id = r.node_id AND h.device = r.device AND h.inode = r.inode
    """)
    db.execute("INSERT OR IGNORE INTO retry_nodes SELECT id FROM resize_totals")


def folder_identities(db, node_id):
    """The folder and its ancestors from the root down, as recorded by the scan."""
    return [(os.fsdecode(path), device, inode, created) for path, device, inode, created in db.execute("""
        WITH RECURSIVE parents(id, parent_id, path, created) AS (
            SELECT id, parent_id, path, created FROM nodes WHERE id = ?
            UNION ALL
            SELECT n.id, n.parent_id, n.path, n.created FROM parents p JOIN nodes n ON n.id = p.parent_id
        )
        SELECT p.path, e.device, e.inode, p.created FROM parents p
        LEFT JOIN entry_identities e ON e.node_id = p.id AND e.kind = 'dir'
        ORDER BY p.id
    """, (node_id,))]


@contextmanager
def open_retry_parents(db, parent_id):
    parents = folder_identities(db, parent_id)
    with ExitStack() as resources:
        fd = None
        for path, device, inode, _ in parents:
            if path == COMPUTER_ROOT:
                continue
            if device is None:
                raise ValueError("The parent folder is missing from the scan index.")
            fd, _ = resources.enter_context(filesystem.open_directory(path, (int(device), int(inode)), fd))
        yield fd


def replace_branch(db, destination, options, root_stat, node_id, progress):
    old = db.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
    path = os.fsdecode(old["path"])
    parent_id = old["parent_id"]
    db.execute(HIDDEN_LINKS)
    update_devices(db, folder_identities(db, node_id))
    db.execute("CREATE TEMP TABLE retry_nodes (id INTEGER PRIMARY KEY)")
    db.execute("""
        CREATE TEMP TABLE retry_links (
            device TEXT, inode TEXT, old_size INTEGER DEFAULT 0, new_size INTEGER DEFAULT 0, new_logical INTEGER,
            PRIMARY KEY (device, inode)
        ) WITHOUT ROWID
    """)
    mark_branch(db, node_id)
    if not any(row[1] == "indexed_at" for row in db.execute("PRAGMA table_info(nodes)")):
        db.execute("ALTER TABLE nodes ADD COLUMN indexed_at REAL")
    removed = db.execute("""
        SELECT COUNT(*) AS node_count, SUM(1 + hidden_visits) AS visited_count,
               SUM(error_count) AS error_count, SUM(access_error_count) AS access_error_count
        FROM retry_nodes r JOIN nodes n ON n.id = r.id
    """).fetchone()
    if parent_id is not None:
        branch_links(db, "old_size")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='app_metadata'").fetchone():
        db.execute("DELETE FROM app_metadata WHERE node_id IN (SELECT id FROM retry_nodes)")
    db.execute("DELETE FROM hidden_links WHERE node_id IN (SELECT id FROM retry_nodes)")
    db.execute("DELETE FROM entry_identities WHERE node_id IN (SELECT id FROM retry_nodes)")
    db.execute("DELETE FROM nodes WHERE id IN (SELECT id FROM retry_nodes)")
    scanner = Scanner(db, os.fspath(options.root), destination, options,
                      root_stat.st_dev if root_stat else None, progress, partial=True)
    with open_retry_parents(db, parent_id) as parent_fd:
        replacement_id = scanner.scan(root_stat if parent_id is None else None, path=path,
                                      parent_id=parent_id, parent_fd=parent_fd, kind_hint=old["type"])
    new = db.execute("SELECT * FROM nodes WHERE id = ?", (replacement_id,)).fetchone()
    db.execute("DELETE FROM retry_nodes")
    mark_branch(db, replacement_id)
    if parent_id is not None:
        branch_links(db, "new_size")
        size_delta = new["size_total"] - old["size_total"]
        apparent_delta = (new["apparent_total"] or 0) - (old["apparent_total"] or 0)
        files_delta = new["file_count"] - old["file_count"]
        deltas = shared_link_deltas(db, parent_id)
        db.executemany("""
            UPDATE nodes SET size_total = size_total + ?,
                             apparent_total = COALESCE(apparent_total, 0) + ?,
                             file_count = file_count + ?
            WHERE id = ?
        """, ((size_delta - shared, apparent_delta, files_delta, ancestor)
              for ancestor, shared in deltas.items()))
        resize_shared_links(db)
        # A parent's totals are recalculated without re-reading its other children.
        db.executemany("INSERT OR IGNORE INTO retry_nodes VALUES (?)", ((ancestor,) for ancestor in deltas))
    additions = {
        "node_count": scanner.indexed,
        "visited_count": scanner.visited,
        "error_count": scanner.errors,
        "access_error_count": scanner.access_errors,
    }
    result = {key: value - removed[key] + json.loads(db.execute(
        "SELECT value FROM meta WHERE key = ?", (key,),
    ).fetchone()[0]) for key, value in additions.items()}
    root = db.execute("SELECT id, size_total, apparent_total, file_count FROM nodes WHERE parent_id IS NULL").fetchone()
    result.update(root_id=root[0], size_total=root[1], apparent_total=root[2], file_count=root[3])
    return result, ("retry_denied" if access_error(new["error"]) else
                    "retry_errors" if scanner.errors else
                    "retry_skipped" if new["skip_reason"] else "retry_done")


def packages_with_new_links(db):
    """Find packages whose files were linked from the retried folder after the scan.

    A collapsed package records the logical size only of files that already had several names.
    """
    return [row[0] for row in db.execute("""
        SELECT DISTINCT e.node_id FROM retry_links r CROSS JOIN entry_identities e USING (device, inode)
        JOIN nodes n ON n.id = e.node_id
        LEFT JOIN hidden_links h ON h.node_id = e.node_id AND h.device = e.device AND h.inode = e.inode
        WHERE r.new_logical IS NOT NULL AND e.kind = 'file' AND n.type <> 'file' AND h.node_id IS NULL
    """)]


def save_result(db, result, scanned_at):
    db.execute("UPDATE nodes SET indexed_at = ? WHERE id IN (SELECT id FROM retry_nodes)", (scanned_at,))
    db.executemany("UPDATE meta SET value = ? WHERE key = ?", ((json.dumps(value), key) for key, value in result.items()))


def rescan_packages(db, nodes, replace):
    """Read again what the index alone cannot update. An unavailable package keeps its last known size."""
    for node in nodes:
        db.execute("SAVEPOINT package")
        try:
            result, _ = replace(node)
            save_result(db, result, time.time())
        except (OSError, ValueError):
            db.execute("ROLLBACK TO package")
        db.execute("RELEASE package")


def retry_index(options, node_id, generation, *, progress=None, publish_lock=None, cancelled=None, begin_publish=None):
    """Rescan one indexed branch and publish its changes with the existing tree."""
    started, start_clock = time.time(), time.monotonic()
    destination = Path(options.db)
    root = os.fspath(options.root)
    root_stat = None if root == COMPUTER_ROOT else filesystem.metadata(root)
    with index_workfile(destination) as temporary:
        with closing(sqlite3.connect(temporary)) as db:
            db.row_factory = sqlite3.Row
            with publish_lock if publish_lock is not None else nullcontext():
                with closing(sqlite3.connect(readonly_uri(destination), uri=True)) as source:
                    if scan_generation(source) != generation:
                        raise ValueError("The index changed before the retry scan.")
                    source.backup(db, pages=256, progress=lambda *_: check_cancelled(cancelled))
            if cancelled is not None:
                db.set_progress_handler(cancelled, 1000)
            with db:
                preserve_full_scan(db)

                def replace(node):
                    for table in ("retry_nodes", "retry_links", "resized_links", "resize_totals"):
                        db.execute(f"DROP TABLE IF EXISTS temp.{table}")
                    return replace_branch(db, destination, options, root_stat, node, progress)

                result, message = replace(node_id)
                save_result(db, result, time.time())
                rescan_packages(db, packages_with_new_links(db), replace)
                result = {key: json.loads(db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()[0])
                          for key in result}
                result.update(started_at=started, scanned_at=time.time(), duration_seconds=time.monotonic() - start_clock)
                save_result(db, result, result["scanned_at"])
        publish_index(temporary, destination, root_stat, publish_lock, cancelled, generation=generation,
                      begin_publish=begin_publish)
    return result, message
