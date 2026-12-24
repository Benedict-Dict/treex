"""Handle Treex resources and actions for the desktop viewers."""

import os
import sqlite3
import subprocess
import sys
from pathlib import PureWindowsPath

from treex import __version__
from treex.platforms import filesystem
from treex.scanning.scan import COMPUTER_ROOT, display_text
from treex.storage.index_reader import APIError, Index, raw_path
from treex.storage.review_store import sample_space, space_locations
from treex.storage.scan_history import change_page

from .scan_jobs import ScanJob
from .validation import integer, query_parameters


# Early indexes guessed which app each folder came from. That data is no longer shown.
LEGACY_META = ("origin_directories", "unknown_directories", "catalog_apps")


class TreexAPI:
    read_routes = frozenset((
        "/api/version", "/api/meta", "/api/node", "/api/children", "/api/path", "/api/scan/status",
        "/api/search", "/api/rank", "/api/errors", "/api/overview", "/api/history", "/api/generated",
        "/api/review", "/api/space", "/api/snapshots", "/api/snapshots/compare",
    ))
    scan_routes = frozenset(("/api/scan", "/api/scan/retry", "/api/snapshots/create"))
    action_routes = frozenset(("/api/scan/cancel", "/api/reveal", "/api/review/add", "/api/review/remove", "/api/review/check",
                               "/api/space/start", "/api/space/check"))

    def __init__(self, db, root=None, *, exclude=()):
        self.index = Index(db)
        self.scans = ScanJob(self.index, root, exclude=exclude)
        self.review = self.scans.snapshots.review

    def start_scan(self, path, query, generation=None):
        if path == "/api/snapshots/create":
            params = query_parameters(query, {"id", "snapshot", "title"})
            if len(params.get("title", "")) > 80:
                raise APIError(400, "invalid_parameter", "The title is too long.")
            try:
                return self.scans.start(snapshot=params, generation=generation)
            except (OSError, sqlite3.Error) as error:
                raise APIError(503, "snapshotUnavailable", "Snapshots are unavailable.") from error
        if path == "/api/scan/retry":
            params = query_parameters(query, {"id"})
            return self.scans.start(retry_id=integer(params, "id", minimum=1), generation=generation)
        query_parameters(query, set())
        return self.scans.start()

    def reveal(self, query, generation):
        if generation is None or sys.platform not in ("darwin", "win32"):
            raise APIError(400, "revealFailed", "A file from the current index is required.")
        params = query_parameters(query, {"id"})
        with self.index.connect(generation) as db:
            path = Index.node(db, integer(params, "id", minimum=1))
        raw = path.get("path_bytes")
        filename = os.fsdecode(bytes.fromhex(raw)) if raw else path["path"]
        return self.show_path(filename)

    @staticmethod
    def show_path(filename):
        if not os.path.isabs(filename) or not os.path.lexists(filename):
            raise APIError(404, "revealFailed", "The path is no longer available.")
        try:
            filesystem.reveal(filename)
        except (OSError, subprocess.SubprocessError) as error:
            raise APIError(503, "revealFailed", "Could not reveal the file in the system file manager.") from error
        return {}

    def review_page(self, query, generation):
        params = query_parameters(query, {"limit", "offset"})
        limit = integer(params, "limit", default=40, minimum=1, maximum=100)
        offset = integer(params, "offset", default=0)
        rows = self.review.items(limit + 1, offset)
        nodes = {}
        if rows:
            try:
                with self.index.connect(generation) as db:
                    nodes = {row["id"]: Index.find_path(db, row["path"]) for row in rows[:limit]}
            except APIError as error:
                if error.code not in ("index_missing", "index_unavailable", "unsupported_index"):
                    raise
        items = []
        for row in rows[:limit]:
            node = nodes.get(row["id"])
            known = node and not node["error"] and not node["skip_reason"]
            items.append({
                "id": row["id"], "path": display_text(row["path"]), "type": row["type"],
                "partial": bool(row["partial"] or (node and row["indexed_at"] == node["indexed_at"]
                                                   and node.get("partial"))),
                "added_at": row["added_at"], "size": row["size"], "indexed_at": row["indexed_at"],
                "file_count": row["file_count"], "indexed_size": node["size_total"] if known else None,
                "checked_at": row["checked_at"], "state": row["state"] or "unverified",
                "current_size": row["checked_size"], "node": node,
                "snapshot": row["snapshot"], "snapshot_at": row["measured_at"],
                "snapshot_size": row["allocated"], "snapshot_unavailable": row["unavailable"],
            })
        return {"items": items, "next_offset": offset + limit if len(rows) > limit else None}

    def add_review(self, query, generation):
        if generation is None:
            raise APIError(409, "index_changed", "The current index version is required.")
        params = query_parameters(query, {"id", "change"})
        if len(params) != 1:
            raise APIError(400, "invalid_parameter", "Specify one file or one history row.")
        with self.index.connect(generation) as db:
            if "change" in params:
                change_id = integer(params, "change", minimum=1)
                path = Index.change_path(db, change_id)
                node = Index.find_path(db, path) if path is not None else None
            else:
                node = Index.node(db, integer(params, "id", minimum=1))
            if not node or node["path"] == COMPUTER_ROOT:
                raise APIError(404, "node_missing", "The path is missing from the current index.")
            identity = Index.entry_identity(db, node["id"], "file" if node["type"] == "file" else "dir")
        known = not node["error"] and not node["skip_reason"]
        folder = node["type"] in ("dir", "bundle")
        fingerprint = None
        if known:
            # Match the legacy fingerprint using only indexed fields. Missing values are unknown.
            keys = ("created", "modified", "apparent_size", "mode", "flags", "uid", "gid")
            fingerprint = [*(identity or (None, None)), *(node.get(key) for key in keys)]
        return {"added": self.review.add(raw_path(node), node["type"], node["size_total"] if known else None,
                                         node["file_count"] if folder and known else None, fingerprint,
                                         node["indexed_at"], partial=node.get("partial", False))}

    def action(self, path, query, generation):
        if path == "/api/scan/cancel":
            params = query_parameters(query, {"job"})
            return self.scans.cancel(params.get("job"))
        try:
            if path == "/api/reveal":
                return self.reveal(query, generation)
            if path == "/api/review/add":
                return self.add_review(query, generation)
            if path == "/api/review/check":
                query_parameters(query, set())
                return self.review.check_paths(filesystem)
            if path == "/api/review/remove":
                params = query_parameters(query, {"id"})
                self.review.remove(integer(params, "id", minimum=1))
                return {}
            if path == "/api/space/start":
                query_parameters(query, set())
                with self.index.connect(generation) as db:
                    roots = Index.storage_roots(db, Index.meta(db))
                locations = space_locations((display_text(r["path"]), os.fsdecode(r["path"])) for r in roots)
                sample = sample_space(locations, filesystem)
                if not any(volume["free"] is not None for volume in sample["volumes"]):
                    raise APIError(503, "spaceUnavailable", "Free space on the volumes is unavailable.")
                return self.review.start_measurement(sample)
            if path == "/api/space/check":
                params = query_parameters(query, {"id"})
                baseline = self.review.measurement()
                if not baseline or baseline["id"] != params.get("id"):
                    raise APIError(409, "spaceChanged", "The baseline measurement changed.")
                sample = sample_space(((item["path"], item["location"]) for item in baseline["before"]["volumes"]),
                                      filesystem)
                result = self.review.compare_measurement(baseline["id"], sample)
                if result is None:
                    raise APIError(409, "spaceChanged", "The baseline measurement changed.")
                return result
        except (sqlite3.Error, OSError) as error:
            raise APIError(503, "reviewUnavailable", "The review store is unavailable.") from error
        raise APIError(404, "not_found", "Endpoint not found.")

    def get_resource(self, path, query, generation=None):
        if path == "/api/version":
            query_parameters(query, set())
            return {"version": __version__}
        if path == "/api/scan/status":
            query_parameters(query, set())
            root = self.scans.root
            return {**self.scans.status(), "configured_root": os.fspath(root) if root is not None else None}
        if path == "/api/meta":
            query_parameters(query, set())
            with self.index.connect() as db:
                meta = Index.meta(db)
            for key in LEGACY_META:
                meta.pop(key, None)
            return meta
        if path == "/api/overview":
            query_parameters(query, set())
            try:
                measurement = self.review.measurement() if self.review.path.exists() else None
            except (OSError, sqlite3.Error):
                measurement = None
            with self.index.connect(generation) as db:
                return Index.overview(db, measurement)
        if path in ("/api/review", "/api/space"):
            try:
                if path == "/api/review":
                    return self.review_page(query, generation)
                query_parameters(query, set())
                return self.review.measurement()
            except (sqlite3.Error, OSError) as error:
                raise APIError(503, "reviewUnavailable", "The review store is unavailable.") from error
        if path == "/api/generated":
            params = query_parameters(query, {"kind", "sort", "limit", "offset"})
            kind, sort = params.get("kind", "all"), params.get("sort", "size")
            if kind not in ("all", "dependencies", "environment", "build", "cache") or sort not in ("size", "files"):
                raise APIError(400, "invalid_parameter", "Invalid project data filter.")
            with self.index.connect(generation) as db:
                return Index.generated(db, kind, sort, integer(params, "limit", default=30, minimum=1, maximum=100),
                                       integer(params, "offset", default=0))
        if path == "/api/snapshots":
            params = query_parameters(query, {"available", "grouped", "snapshot"})
            grouped = integer(params, "grouped", default=0, maximum=1)
            snapshot = integer(params, "snapshot", minimum=1) if "snapshot" in params else None
            try:
                if integer(params, "available", default=0, maximum=1):
                    return {"available": self.scans.snapshots.available()}
                if grouped or snapshot is not None:
                    return self.scans.snapshots.series(snapshot, include_paths=bool(grouped))
                return {"items": self.scans.snapshots.catalog()}
            except (OSError, sqlite3.Error) as error:
                raise APIError(503, "snapshotUnavailable", "Snapshots are unavailable.") from error
        if path in ("/api/history", "/api/snapshots/compare"):
            snapshots = path == "/api/snapshots/compare"
            keys = {"view", "metric", "status", "folder", "limit", "offset"}
            params = query_parameters(query, keys | ({"before", "after"} if snapshots else {"report"}))
            view = params.get("view", "folders")
            metric = params.get("metric", "allocated")
            status = params.get("status", "")
            if (view not in ("folders", "files", "coverage") or metric not in ("allocated", "logical")
                    or status not in ("", "added", "removed", "moved", "grown", "shrunk", "modified")):
                raise APIError(400, "invalid_parameter", "Invalid history filter.")
            folder = integer(params, "folder", minimum=1) if "folder" in params else None
            filters = dict(view=view, metric=metric, status=status, folder=folder,
                           limit=integer(params, "limit", default=40, minimum=1, maximum=100),
                           offset=integer(params, "offset", default=0))
            if snapshots:
                try:
                    page = self.scans.snapshots.compare(integer(params, "before", minimum=1),
                                                        integer(params, "after", minimum=1), **filters)
                except (sqlite3.Error, OSError, ValueError) as error:
                    raise APIError(409, "snapshotUnavailable", "Snapshots are unavailable or not comparable.") from error
            else:
                with self.index.connect(generation) as db:
                    meta = Index.meta(db)
                    report = params.get("report", "latest")
                    if report not in ("latest", "previous") or (
                        report == "previous" and not meta.get("history", {}).get("previous")
                    ):
                        raise APIError(400, "invalid_parameter", "The comparison is unavailable.")
                    page = change_page(db, meta, previous=report == "previous", **filters)
            for item in page["items"] + ([page["folder"]] if page["folder"] else []):
                for key in ("path", "old_path"):
                    if key in item:
                        item[key] = display_text(item[key])
            return page
        if path in {"/api/search", "/api/rank", "/api/errors"}:
            kind = path.rsplit("/", 1)[-1]
            extra = {
                "search": {"q", "type", "folder", "min_size", "modified_after", "modified_before", "sort"},
                "rank": {"by"}, "errors": set(),
            }[kind]
            params = query_parameters(query, {"limit", "offset"} | extra)
            value = params.get("q", "").strip() if kind == "search" else params.get("by", "size")
            filters = {}
            if kind == "search":
                filters = {name: integer(params, name) for name in
                           ("folder", "min_size", "modified_after", "modified_before") if name in params}
                if "type" in params:
                    filters["type"] = params["type"]
                    if params["type"] not in ("dir", "file", "bundle", "symlink", "other"):
                        raise APIError(400, "invalid_parameter", "Unknown file type.")
                if len(value) > 128 or not (value or filters):
                    raise APIError(400, "invalid_parameter", "Enter a name or set a filter.")
                if "sort" in params:
                    if params["sort"] not in ("size", "age"):
                        raise APIError(400, "invalid_parameter", "Unknown sort order.")
                    filters["sort"] = params["sort"]
            if kind == "rank" and value not in ("size", "age"):
                raise APIError(400, "invalid_parameter", "Choose sorting by size or age.")
            limit = integer(params, "limit", default=25, minimum=1, maximum=100)
            offset = integer(params, "offset", default=0)
            with self.index.connect(generation) as db:
                return Index.discovery(db, kind, value, limit, offset, filters)
        if path == "/api/children":
            params = query_parameters(query, {"id", "limit", "offset", "hidden", "files", "min_size", "errors", "reveal"})
            node_id = integer(params, "id", minimum=1)
            filters = {
                "limit": integer(params, "limit", default=20, minimum=1, maximum=200),
                "offset": integer(params, "offset", default=0),
                "hidden": integer(params, "hidden", default=0, maximum=1),
                "files": integer(params, "files", default=1, maximum=1),
                "min_size": integer(params, "min_size", default=0),
                "errors": integer(params, "errors", default=1, maximum=1),
                "reveal": integer(params, "reveal", minimum=1) if "reveal" in params else None,
            }
            with self.index.connect(generation) as db:
                return Index.children(db, node_id, **filters)
        if path == "/api/path":
            params = query_parameters(query, {"id", "at", "at_raw"})
            if "at" in params or "at_raw" in params:
                try:
                    if "at_raw" in params:
                        raw = params["at_raw"]
                        if len(raw) > 16384:
                            raise ValueError
                        indexed_path = os.fsdecode(bytes.fromhex(raw))
                    else:
                        indexed_path = params["at"]
                except ValueError as error:
                    raise APIError(400, "invalid_parameter", "Invalid path from the index.") from error
                if (len(params) != 1 or len(indexed_path) > 32767
                        or not (indexed_path == COMPUTER_ROOT or indexed_path.startswith("/")
                                or PureWindowsPath(indexed_path).is_absolute())):
                    raise APIError(400, "invalid_parameter", "Specify one absolute path from the index.")
                with self.index.connect(generation) as db:
                    return Index.path_at(db, indexed_path)
        else:
            params = query_parameters(query, {"id"})
        node_id = integer(params, "id", minimum=1)
        with self.index.connect(generation) as db:
            if path == "/api/node":
                return Index.node(db, node_id)
            return Index.path_to(db, node_id)
