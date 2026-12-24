"""Decode index metadata, volume summaries and individual node records."""

import json
import ntpath
import sys

from treex.indexing.models import COMPUTER_ROOT
from treex.indexing.paths import display_text

from .index_connection import APIError
from .scan_history import normalize_history

MAX_SAFE_JS_INTEGER = 2**53 - 1


def node_json(row):
    # Only indexes of early versions have origin_id.
    internal = ("name_fold", "error_count", "access_error_count", "hidden_visits", "move_key", "origin_id")
    node = {key: display_text(row[key]) for key in row.keys() if key not in internal}
    if "path" in node and isinstance(row["path"], bytes):
        node["path_bytes"] = row["path"].hex()
    for key in ("is_hidden", "has_children"):
        if key in node:
            node[key] = bool(node[key])
    return node


def raw_path(node):
    return bytes.fromhex(node["path_bytes"]) if node.get("path_bytes") else node["path"]


def read_meta(db):
    try:
        return normalize_history({row["key"]: json.loads(row["value"])
                                  for row in db.execute("SELECT key, value FROM meta")})
    except ValueError as error:
        raise APIError(503, "index_unavailable", "Could not read the Treex metadata.") from error


def node(db, node_id):
    row = db.execute(
        """SELECT nodes.*, EXISTS (
            SELECT 1 FROM nodes AS child WHERE child.parent_id = nodes.id
        ) AS has_children FROM nodes WHERE id = ?""",
        (node_id,),
    ).fetchone()
    if row is None:
        raise APIError(404, "node_missing", "The node is missing from the current index.")
    node = db.annotate(node_json(row))
    if node.get("indexed_at") is None:
        node["indexed_at"] = db.full_index_date
    if sys.platform == "darwin" and node["type"] == "bundle" and node["name"].lower().endswith(".app"):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='app_metadata'").fetchone():
            node["app_candidate"] = True
        elif db.execute("SELECT 1 FROM app_metadata WHERE node_id = ?", (node_id,)).fetchone():
            node["is_app"] = True
    for key in ("size_total", "apparent_total", "apparent_size"):
        value = node.get(key)
        if value is not None and value > MAX_SAFE_JS_INTEGER:
            node[f"{key}_exact"] = str(value)
    return node


def change_path(db, change_id):
    history = read_meta(db).get("history", {})
    if history.get("status") != "ready" or (history.get("empty") and not history.get("previous")):
        return None
    row = db.execute(
        "SELECT path FROM scan_changes WHERE id = ? AND status NOT IN ('removed', 'unavailable')",
        (change_id,),
    ).fetchone()
    return row["path"] if row else None


def entry_identity(db, node_id, kind):
    if db.execute("PRAGMA user_version").fetchone()[0] < 4:
        return None
    row = db.execute(
        "SELECT device, inode FROM entry_identities WHERE node_id = ? AND kind = ?", (node_id, kind)
    ).fetchone()
    return (row["device"], row["inode"]) if row else None


def retry_node(db, node_id):
    if db.execute("PRAGMA user_version").fetchone()[0] < 4:
        raise APIError(409, "retry_reindex", "Update the index to retry the folder scan.")
    row = db.execute(
        "SELECT name, type, error, skip_reason FROM nodes WHERE id = ?", (node_id,)
    ).fetchone()
    if row is None:
        raise APIError(404, "node_missing", "The node is missing from the current index.")
    return node_json(row)


def storage_roots(db, meta):
    root = db.execute("SELECT id, path FROM nodes WHERE id = ?", (meta["root_id"],)).fetchone()
    if root is None:
        raise APIError(503, "index_unavailable", "The root is missing from the index.")
    return (db.execute("SELECT id, path FROM nodes WHERE parent_id = ? ORDER BY name", (root["id"],)).fetchall()
            if root["path"] == COMPUTER_ROOT else [root])


def space_coverage(meta, paths):
    """Compare the index with the used space of the same scan, or return None if they cover different areas."""
    windows = meta.get("platform") == "win32"
    if not all(ntpath.dirname(path) == path if windows else path == "/" for path in paths):
        return None
    # Crossing into other volumes adds files that the used space of the scanned volumes does not contain.
    if meta.get("cross_devices") and any(path not in paths for path, _ in meta.get("scan_mounts", [])):
        return None
    volumes = (meta.get("space_sample") or {}).get("volumes", [])
    used = [volume.get("used") for volume in volumes]
    if not used or None in used:
        return None
    return {"used": sum(used), "uncounted": sum(used) - meta["size_total"]}


def overview(db, measurement=None):
    meta = read_meta(db)
    roots = storage_roots(db, meta)
    sample = meta.get("space_sample")
    paths = [display_text(item["path"]) for item in roots]
    if measurement:
        latest = measurement["after"] or measurement["before"]
        if ([v["path"] for v in latest["volumes"]] == paths
                and (not sample or latest["at"] > sample["at"])):
            sample = latest
    volumes = sample["volumes"] if sample else [dict(path=p, free=None, total=None) for p in paths]
    directories = []
    for item in roots:
        directories.extend(db.execute(
            "SELECT id, name, path, type, size_total FROM nodes WHERE parent_id = ? AND type = 'dir' "
            "AND error IS NULL AND skip_reason IS NULL ORDER BY size_total DESC, id LIMIT 13",
            (item["id"],),
        ))
    directories.sort(key=lambda item: (-item["size_total"], item["id"]))
    return {"directories": [db.annotate(node_json(item)) for item in directories[:12]],
            "more_directories": len(directories) > 12,
            "partial": meta["root_id"] in db.partial_folders or bool(meta.get("error_count")),
            "coverage": space_coverage(meta, paths),
            "space_at": sample["at"] if sample else None,
            "volumes": [{key: volume[key] for key in ("path", "total", "free")} for volume in volumes]}
