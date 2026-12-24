"""Coordinate scans, retries and snapshots through cancellation and publication."""

import os
import sys
import threading
import uuid
from dataclasses import asdict, replace

from treex.scanning.scan import COMPUTER_ROOT, ScanOptions, access_error, build_index, retry_index
from treex.storage.index_reader import APIError, Index, raw_path
from treex.storage.review_store import ReviewStore
from treex.storage.snapshots import Snapshots

from .validation import integer


class ScanJob:
    def __init__(self, index, root, *, exclude=()):
        self.index = index
        self.snapshots = Snapshots(ReviewStore(index.path))
        self.root = root
        self.exclude = exclude
        self.lock = threading.Lock()
        self.state = {"state": "idle", "progress": None, "error": None}
        self.worker = None
        self.closed = False
        self.cancelled = threading.Event()

    def options(self):
        if self.root is not None:
            if sys.platform == "darwin" and self.index.path.exists():
                with self.index.connect() as db:
                    meta = self.index.meta(db)
                root = os.path.abspath(os.path.expanduser(self.root))
                if meta.get("platform") == sys.platform and meta.get("root") == root:
                    saved = self.options_from_meta(meta)
                    return replace(saved, exclude=tuple(dict.fromkeys((*saved.exclude, *self.exclude))))
            return ScanOptions(root=self.root, db=self.index.path, exclude=self.exclude,
                               cross_devices=sys.platform == "darwin" and os.fspath(self.root) == "/")
        try:
            with self.index.connect() as db:
                meta = self.index.meta(db)
        except APIError as error:
            if error.code != "index_missing":
                raise
            return ScanOptions(db=self.index.path)
        return self.options_from_meta(meta)

    def options_from_meta(self, meta):
        try:
            return ScanOptions(
                db=self.index.path,
                root=meta["root"],
                cross_devices=meta["cross_devices"],
                include_volumes=meta["include_volumes"],
                follow_bundles=meta["follow_bundles"],
                exclude=tuple(meta["exclude"]),
            )
        except (KeyError, TypeError) as error:
            raise APIError(503, "index_unavailable", "Could not read the scan settings.") from error

    def status(self):
        with self.lock:
            return self.state.copy()

    def retry_target(self, node_id, generation):
        if generation is None:
            raise APIError(409, "index_changed", "A retry scan needs the current index.")
        with self.index.connect(generation) as db:
            node = Index.retry_node(db, node_id)
            if node["type"] not in ("dir", "bundle") or node["skip_reason"] or not access_error(node["error"]):
                raise APIError(409, "retry_unavailable", "A retry scan is available only for a folder with an access error.")
            meta = self.index.meta(db)
            return self.options_from_meta(meta), meta["scanned_at"], node["name"]

    def snapshot_target(self, params, generation):
        if not generation or ("id" in params) == ("snapshot" in params):
            raise APIError(400, "snapshotUnavailable", "Select a folder from the current index.")
        with self.index.connect(generation) as db:
            meta = Index.meta(db)
            if "snapshot" in params:
                with self.snapshots.review.read() as store:
                    path = Snapshots.raw_path(store, integer(params, "snapshot", minimum=1))
                node = Index.find_path(db, path) if path is not None else None
            else:
                node = Index.node(db, integer(params, "id", minimum=1))
            identity = Index.entry_identity(db, node["id"], "dir") if node else None
            if identity:
                identity = (int(identity[0]), int(identity[1]), node.get("created"))
        if not node or node["type"] not in ("dir", "bundle") or node.get("skip_reason") or node["path"] == COMPUTER_ROOT:
            raise APIError(404, "snapshotUnavailable", "The folder is missing from the current index.")
        root = os.fsdecode(raw_path(node))
        if not os.path.isabs(root):
            raise APIError(400, "snapshotUnavailable", "Invalid path.")
        exclusions = {os.path.abspath(os.path.join(meta["root"], path)) for path in meta.get("exclude", [])}
        exclusions.update(self.exclude)
        return ScanOptions(root=root, db=self.index.path, follow_bundles=True, exclude=tuple(sorted(exclusions)),
                           snapshot_identity=identity)

    def start(self, *, retry_id=None, generation=None, snapshot=None):
        with self.lock:
            if self.closed:
                raise APIError(503, "scan_unavailable", "The backend is shutting down.")
            if self.state["state"] == "running":
                raise APIError(409, "scan_running", "A scan is already running.")
            if snapshot is not None:
                options = self.snapshot_target(snapshot, generation)
                target = {"snapshot": True}
            elif retry_id is None:
                options = self.options()
                target = {}
            else:
                options, generation, name = self.retry_target(retry_id, generation)
                target = {"retry_name": name}
            self.cancelled.clear()
            self.state = {"state": "running", "job": uuid.uuid4().hex, "progress": None, "error": None, **target}
            self.worker = threading.Thread(
                target=self.run, args=(options, retry_id, generation, snapshot), name="treex-scan", daemon=False
            )
            try:
                self.worker.start()
            except RuntimeError as error:
                self.state.update(state="failed", error="Could not start the scan thread.")
                raise APIError(503, "scan_unavailable", self.state["error"]) from error
            return self.state.copy()

    def cancel(self, job):
        with self.lock:
            if not job or job != self.state.get("job"):
                raise APIError(409, "scan_changed", "This scan is no longer running.")
            if self.state["state"] == "running" and not self.state.get("publishing"):
                self.cancelled.set()
                self.state["cancelling"] = True
            return self.state.copy()

    def begin_publish(self):
        # Serialize the last cancellation check with accepting a cancellation.
        with self.lock:
            if self.cancelled.is_set():
                raise InterruptedError("The scan was stopped.")
            self.state["publishing"] = True

    def update_progress(self, progress):
        if self.cancelled.is_set():
            raise InterruptedError("The scan was stopped.")
        with self.lock:
            self.state["progress"] = asdict(progress)

    def run(self, options, retry_id, generation, snapshot=None):
        kwargs = {"progress": self.update_progress, "cancelled": self.cancelled.is_set,
                  "begin_publish": self.begin_publish}
        try:
            if snapshot is not None:
                result = self.snapshots.capture(options, snapshot.get("title", "").strip(), **kwargs)
                message = "snapshotSaved"
            elif retry_id is None:
                result, message = build_index(options, publish_lock=self.index.publish_lock, **kwargs), None
            else:
                result, message = retry_index(options, retry_id, generation, publish_lock=self.index.publish_lock, **kwargs)
        except Exception as error:
            with self.lock:
                self.state.pop("publishing", None)
                self.state.pop("cancelling", None)
                if self.cancelled.is_set():
                    self.state.update(state="cancelled", error=None)
                else:
                    self.state.update(state="failed", error=str(error))
        else:
            with self.lock:
                self.state.pop("publishing", None)
                self.state.update(state="succeeded", scanned_at=result["scanned_at"])
                if snapshot is not None:
                    self.state["snapshot_id"] = result["snapshot_id"]
                if message is not None:
                    self.state["message"] = message

    def close(self, *, cancel=False):
        with self.lock:
            self.closed = True
            if cancel and not self.state.get("publishing"):
                self.cancelled.set()
            worker = self.worker
        if worker is not None and worker.is_alive():
            if not cancel:
                print("Treex is finishing the current scan before exiting.", flush=True)
            worker.join()
        self.snapshots.close()
