"""Resolve indexed paths and page through filtered directory children."""

import ntpath
import os
from pathlib import PureWindowsPath

from treex.indexing.models import COMPUTER_ROOT
from treex.indexing.paths import sqlite_text

from .index_connection import APIError, MAX_INTEGER
from .index_metadata import node, node_json, raw_path

NODE_SUMMARY = """
    id, parent_id, name, type, size_total, file_count, modified, is_hidden, error, skip_reason,
    EXISTS (SELECT 1 FROM nodes AS child WHERE child.parent_id = nodes.id) AS has_children
"""


def path_to(db, node_id):
    rows = db.execute(
        """WITH RECURSIVE ancestors(id, parent_id, name, path, type) AS (
            SELECT id, parent_id, name, path, type FROM nodes WHERE id = ?
            UNION ALL
            SELECT p.id, p.parent_id, p.name, p.path, p.type FROM nodes AS p
            JOIN ancestors AS child ON p.id = child.parent_id AND p.id < child.id
        )
        SELECT id, parent_id, name, path, type FROM ancestors ORDER BY id""",
        (node_id,),
    ).fetchall()
    if not rows:
        raise APIError(404, "node_missing", "The node is missing from the current index.")
    return [node_json(row) for row in rows]


def path_at(db, path):
    """Resolve the closest indexed folder using the indexed hierarchy."""
    columns = "id, parent_id, name, path, type"
    root = db.execute(f"SELECT {columns} FROM nodes WHERE parent_id IS NULL").fetchone()
    if root is None:
        raise APIError(404, "node_missing", "The node is missing from the current index.")
    route = [node_json(root)]
    root_path = os.fsdecode(root["path"])
    if root_path == COMPUTER_ROOT:
        if path == COMPUTER_ROOT:
            return route
        drive, _ = ntpath.splitdrive(path)
        volume = db.execute(f"SELECT {columns} FROM nodes WHERE parent_id = ? AND path = ? COLLATE NOCASE",
                            (root["id"], drive.upper() + "\\")).fetchone()
        if volume is None:
            return route
        route.append(node_json(volume))
        root_path = os.fsdecode(volume["path"])
    separator = "/"
    if PureWindowsPath(root_path).is_absolute() and not root_path.startswith("/"):
        separator = "\\"
        root_path = ntpath.normpath(root_path)
        path = ntpath.normpath(path)
    prefix = root_path.rstrip(separator) + separator
    if (ntpath.normcase(path).startswith(ntpath.normcase(prefix)) if separator == "\\" else path.startswith(prefix)):
        for name in path[len(prefix):].split(separator):
            child = db.execute(
                f"SELECT {columns} FROM nodes WHERE parent_id = ? AND name = ? AND type IN ('dir', 'bundle')",
                (route[-1]["id"], sqlite_text(name)),
            ).fetchone()
            if child is None:
                break
            route.append(node_json(child))
    return route


def find_path(db, path):
    decoded = os.fsdecode(path)
    route = path_at(db, decoded)
    nearest = route[-1]
    if raw_path(nearest) == path:
        return node(db, nearest["id"])
    if os.fsdecode(raw_path(nearest)) == os.path.dirname(decoded):
        row = db.execute("SELECT id FROM nodes WHERE parent_id = ? AND name = ? AND path = ?",
                         (nearest["id"], sqlite_text(os.path.basename(decoded)), path)).fetchone()
        if row:
            return node(db, row["id"])
    return None


def children(db, node_id, *, limit, offset, hidden, files, min_size, errors=True, reveal=None):
    if db.execute("SELECT 1 FROM nodes WHERE id = ?", (node_id,)).fetchone() is None:
        raise APIError(404, "node_missing", "The node is missing from the current index.")

    filters = ["parent_id = ?"]
    values = [node_id]
    if not hidden:
        filters.append("is_hidden = 0")
    if not files:
        filters.append("type IN ('dir', 'bundle')")
    if not errors:
        filters.append("error IS NULL")
    if min_size:
        filters.append("(size_total >= ? OR error IS NOT NULL)" if errors else "size_total >= ?")
        values.append(min_size)

    matching = " AND ".join(filters)
    # Legacy indexes are ordered by size alone. Avoid sorting those when
    # there are no errors. New indexes already include the priority key.
    ordered = db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='nodes_tree'").fetchone()
    if not ordered and errors:
        ordered = db.execute(f"SELECT 1 FROM nodes WHERE {matching} AND error IS NOT NULL LIMIT 1", values).fetchone()
    priority = "(error IS NOT NULL) DESC, " if ordered else ""
    subset = f"{matching} ORDER BY {priority}size_total DESC, id"
    rows = db.execute(
        f"SELECT {NODE_SUMMARY} FROM nodes WHERE {subset} LIMIT ? OFFSET ?",
        (*values, limit + 1, offset),
    ).fetchall()
    count = size = incomplete = 0
    after = min(offset + limit, MAX_INTEGER)
    if len(rows) > limit:
        rows.pop()
        count, size, incomplete = db.remaining(offset, rows, matching, subset, values, reveal)
    return {
        "items": [db.annotate(node_json(row)) for row in rows],
        "remaining": {"count": count, "size_total": size, "incomplete": incomplete},
        "next_offset": after if count else None,
    }
