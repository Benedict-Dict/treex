"""Bounded folder previews from an existing Treex index, without filesystem access."""

import os
from collections import defaultdict

from treex.indexing.paths import display_text, sqlite_text
from treex.storage.index_reader import Index

MIN_SIZE = 100 * 1024**2
ROOT_LIMIT = 8
DEPTH = 3
CHILD_LIMIT = 5
EXTENSION_LIMIT = 40


def folder_tree(db, row, depth=0):
    node = {key: row[key] for key in ("size_total", "file_count")}
    node["name"] = display_text(row["name"])
    node["children"] = []
    node["omitted"] = 0
    if row["error"] or row["skip_reason"]:
        node.update(partial=True, size_total=None, file_count=None)
        return node
    if row["id"] in db.partial_folders:
        node["partial"] = True
    if depth == DEPTH:
        node["omitted"] = db.execute(
            "SELECT count(*) FROM nodes WHERE parent_id = ? AND type IN ('dir','bundle')",
            (row["id"],)).fetchone()[0]
        return node

    direct = {"file_count": 0, "size_total": 0}
    children = db.execute("""
        SELECT id, name, type, size_total, file_count, error, skip_reason
        FROM nodes WHERE parent_id = ? ORDER BY size_total DESC, id
    """, (row["id"],))
    for child in children:
        if child["type"] == "file":
            direct["file_count"] += child["file_count"]
            direct["size_total"] += child["size_total"]
        elif child["type"] in ("dir", "bundle"):
            if len(node["children"]) < CHILD_LIMIT:
                node["children"].append(folder_tree(db, child, depth + 1))
            else:
                node["omitted"] += 1
    if direct["file_count"] and (not depth or node["children"]):
        node["direct"] = direct
    return node


def distribution(db, root):
    # Traverse all indexed levels, even branches outside the visible tree.
    rows = db.execute("""
        WITH RECURSIVE dirs(id) AS (
            VALUES (?)
            UNION ALL
            SELECT n.id FROM dirs JOIN nodes n ON n.parent_id = dirs.id
            WHERE n.type IN ('dir', 'bundle')
        )
        SELECT n.type, n.name, n.size_total, n.file_count, n.error, n.skip_reason
        FROM dirs JOIN nodes n ON n.parent_id = dirs.id
    """, (root,))
    totals = defaultdict(lambda: [0, 0])
    issues = 0
    for kind, name, size, count, error, skipped in rows:
        if error or skipped:
            issues += 1
        if kind != "file" or not count:
            continue
        _, suffix = os.path.splitext(display_text(name))
        suffix = suffix.casefold()
        if suffix == ".":
            suffix = ""
        elif suffix and (len(suffix) > 17 or not suffix[1:].isalnum()):
            suffix = None
        values = totals[suffix]
        values[0] += count
        values[1] += size

    ordered = sorted(totals, key=lambda ext: (-totals[ext][1], -totals[ext][0], ext or ""))
    extensions = []
    other_count = other_size = 0
    named = 0
    for suffix in ordered:
        count, size = totals[suffix]
        if suffix is None or (suffix and named >= EXTENSION_LIMIT):
            other_count += count
            other_size += size
        else:
            if suffix:
                named += 1
            extensions.append({"extension": suffix, "file_count": count, "size_total": size})
    if other_count:
        extensions.append({"extension": None, "file_count": other_count, "size_total": other_size})
    return {"extensions": extensions, "issues": issues}


def folder_previews(db, report):
    candidates = []
    for item, path in zip(report.items, report.paths):
        if (item["size_total"] or 0) < MIN_SIZE or item["category"] == "application":
            continue
        key = Index.path_at(db, os.fspath(path))[-1]["id"]
        row = db.execute("""
            SELECT id, name, file_count, size_total, error, skip_reason FROM nodes
            WHERE id = ? AND path = ? AND type = 'dir' AND error IS NULL AND skip_reason IS NULL
        """, (key, sqlite_text(os.fspath(path)))).fetchone()
        if row is not None:
            candidates.append((path, item, row))

    # A nested match is already accounted for by its outer folder.
    paths = {path for path, _, _ in candidates}
    roots = [(item, row) for path, item, row in candidates if paths.isdisjoint(path.parents)]
    roots.sort(key=lambda pair: (-pair[0]["size_total"], pair[0]["path"]))
    folders = []
    for item, row in roots[:ROOT_LIMIT]:
        folders.append({"id": item["id"], "path": item["path"], "reason": item["reason"],
                        **folder_tree(db, row), **distribution(db, row["id"])})
    return {"items": folders, "minimum": MIN_SIZE, "depth": DEPTH, "child_limit": CHILD_LIMIT,
            "omitted": len(roots) - len(folders)}
