"""Read saved catalog entries and refresh package facts only on explicit checks."""

import os
from pathlib import Path

from treex.indexing.paths import sqlite_text
from treex.storage.index_reader import Index, node_json

from treex.platforms import app_metadata_macos as app_metadata
from .link_report import path_label


def current_stamp(path):
    try:
        return app_metadata.plist_stamp((path / "Contents" / "Info.plist").lstat())
    except OSError:
        return None


def indexed_apps(db, *, saved=False, selected=None, checked=None):
    columns = "id, parent_id, name, path, type, size_total, error, skip_reason, created, modified, file_count"
    if saved:
        rows = db.execute(f"""
            SELECT {columns}, bundle_id, display_name, version FROM app_metadata
            JOIN nodes ON nodes.id = app_metadata.node_id
            WHERE type = 'bundle' AND skip_reason IS NULL ORDER BY size_total DESC, id
        """)
    else:
        rows = db.execute(f"""
            SELECT {columns} FROM nodes
            WHERE type IN ('file', 'bundle') AND type = 'bundle' AND CAST(name AS TEXT) LIKE '%.app'
            AND skip_reason IS NULL ORDER BY size_total DESC, id
        """)
    # Only an explicit link check can reach this branch. Older databases without
    # stamps use the full check until the user explicitly refreshes the catalog.
    if selected and checked is None:
        checked = {}
        if any(col[1] == "plist_stamp" for col in db.execute("PRAGMA table_info(app_metadata)")):
            checked = {key: (stamp, identifier, version) for key, stamp, identifier, version in db.execute(
                "SELECT node_id, plist_stamp, bundle_id, version FROM app_metadata"
            )}
    for row in rows:
        path = Path(os.fsdecode(row["path"]))
        if any(parent.suffix.casefold() in (".app", ".appex", ".xpc", ".bundle")
               or parent.name in (".Trash", ".Trashes") for parent in path.parents):
            continue
        stamp = None
        if saved:
            info = {"CFBundleIdentifier": row["bundle_id"], "CFBundleName": row["display_name"],
                    "CFBundleShortVersionString": row["version"]}
        elif selected and path == selected[0]:
            info = selected[1]
        elif selected:
            previous, identifier, version = checked.get(row["id"], (None, None, None))
            stamp = current_stamp(path)
            if stamp is None:
                continue
            # Same-ID packages need full current metadata, including build and executable.
            if previous == stamp and identifier.casefold() != selected[1]["CFBundleIdentifier"].casefold():
                info = {"CFBundleIdentifier": identifier, "CFBundleShortVersionString": version}
            else:
                info = app_metadata.app_info(path)
        else:
            stamp = current_stamp(path)
            info = app_metadata.app_info(path)
        if info:
            yield row, path, info, stamp


def catalog_groups(db, *, saved):
    groups = {}
    checked = None if saved else {}
    for row, path, info, stamp in indexed_apps(db, saved=saved):
        identifier = info["CFBundleIdentifier"]
        if checked is not None:
            checked[row["id"]] = stamp, identifier, app_metadata.app_version(info)
        key = identifier.casefold()
        if key in groups:
            groups[key]["package_count"] += 1
            continue
        item = db.annotate(node_json(row))
        item["display_name"] = app_metadata.display_name(info) or path_label(path.stem)
        item.update(bundle_id=identifier, version=app_metadata.app_version(info), package_count=1)
        groups[key] = item
    return list(groups.values()), checked


def indexed_sizes(index, targets, generation, partial):
    sizes, parents = {}, {}
    with index.connect(generation) as db:
        for key, target in targets.items():
            parent = target.path.parent
            if parent not in parents:
                route = Index.path_at(db, os.fspath(parent))
                last = route[-1]
                raw = last.get("path_bytes")
                path = os.fsdecode(bytes.fromhex(raw)) if raw else last["path"]
                parents[parent] = last["id"] if path == os.fspath(parent) else None
            row = db.execute(
                "SELECT id, size_total FROM nodes WHERE ((parent_id = ? AND name = ?) OR parent_id IS NULL) "
                "AND path = ? AND error IS NULL AND skip_reason IS NULL",
                (parents[parent], sqlite_text(target.path.name), sqlite_text(os.fspath(target.path))),
            ).fetchone()
            sizes[key] = row["size_total"] if row is not None else None
            if row and row["id"] in db.partial_folders:
                partial.add(key)
    return sizes
