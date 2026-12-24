"""Serve the native Treex window through its private process pipes."""

import argparse
import json
import os
import queue
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from treex.api.preferences import read_preferences, save_preferences
from treex.api.routes import TreexAPI
from treex.api.validation import integer, query_parameters
from treex.platforms import filesystem
from treex.scanning.scan import COMPUTER_ROOT
from treex.storage.index_reader import APIError

# These only touch the locked scan state and must stay responsive during slow queries.
SCAN_CONTROLS = {("GET", "/api/scan/status"), ("POST", "/api/scan/cancel")}
END = object()


def dispatch(api, preferences_path, request, links=None):
    if not isinstance(request, dict) or not isinstance(request.get("target"), str):
        raise ValueError("Invalid request")
    method = request["method"]
    if not isinstance(method, str) or not request["target"].startswith("/") or request["target"].startswith("//"):
        raise ValueError("Invalid request")
    target = urlsplit(request["target"])
    if target.scheme or target.netloc or target.fragment:
        raise ValueError("An internal Treex path is required.")
    if target.path == "/preferences":
        query_parameters(target.query, set())
        if method == "GET":
            return 200, read_preferences(preferences_path)
        if method == "PUT":
            save_preferences(preferences_path, request["preferences"])
            return 200, {}
    generation = request.get("generation")
    if method == "POST" and target.path in api.action_routes:
        return 200, api.action(target.path, target.query, generation)
    if links is not None and sys.platform == "darwin":
        from treex.applications.app_links_macos import PAGE_SIZE

        if method == "GET" and target.path == "/api/apps":
            params = query_parameters(target.query, {"limit", "offset"})
            return 200, links.catalog(generation, integer(params, "limit", default=25, minimum=1, maximum=100),
                                        integer(params, "offset", default=0))
        if method == "POST" and target.path == "/api/apps/check":
            query_parameters(target.query, set())
            return 200, links.catalog(generation, 25, 0, check=True)
        if method == "POST" and target.path == "/api/app-links":
            params = query_parameters(target.query, {"id", "limit"})
            return 200, links.preview(integer(params, "id", minimum=1), generation,
                                      integer(params, "limit", default=PAGE_SIZE, minimum=1, maximum=200))
        if method == "GET" and target.path == "/api/app-links-page":
            params = query_parameters(target.query, {"report", "offset", "limit"})
            active = links.active_report(params.get("report"), generation)
            return 200, active.page(integer(params, "offset"),
                                    integer(params, "limit", default=PAGE_SIZE, minimum=1, maximum=200))
        if method == "POST" and target.path == "/api/app-reveal":
            params = query_parameters(target.query, {"id", "report"})
            return 200, links.reveal(params.get("report"), integer(params, "id"), generation)
    if method == "POST" and target.path in api.scan_routes:
        return 202, api.start_scan(target.path, target.query, generation)
    if method == "GET" and target.path in api.read_routes:
        return 200, api.get_resource(target.path, target.query, generation)
    raise APIError(404, "not_found", "Endpoint not found.")


def respond(api, preferences_path, request, links=None):
    try:
        status, payload = dispatch(api, preferences_path, request, links)
    except APIError as error:
        status = error.status
        payload = {"error": {"code": error.code, "message": str(error)}}
    except (KeyError, TypeError, ValueError, RecursionError):
        status = 400
        payload = {"error": {"code": "invalid_target", "message": "Invalid Treex request."}}
    except OSError as error:
        status = 503
        payload = {"error": {"code": "requestError", "message": str(error)}}
    reply = {"status": status, "payload": payload}
    if isinstance(request, dict) and type(request.get("id")) is int:
        reply["id"] = request["id"]
    return json.dumps(reply, separators=(",", ":")) + "\n"


def overtakes(request):
    # Without an ID the host matches replies by order, so nothing may be reordered.
    if not isinstance(request, dict) or type(request.get("id")) is not int:
        return False
    method, target = request.get("method"), request.get("target")
    return (isinstance(method, str) and isinstance(target, str)
            and (method, target.partition("?")[0]) in SCAN_CONTROLS)


def serve(api, preferences_path, links=None):
    requests = queue.SimpleQueue()
    output_lock = threading.Lock()

    def answer(request):
        reply = respond(api, preferences_path, request, links)
        with output_lock:
            sys.stdout.write(reply)
            sys.stdout.flush()

    def read():
        try:
            for line in sys.stdin.buffer:
                try:
                    request = json.loads(line) if len(line) <= 65537 else None
                except (ValueError, RecursionError):
                    request = None
                if overtakes(request):
                    answer(request)
                else:
                    requests.put(request)
        finally:
            requests.put(END)

    threading.Thread(target=read, name="treex-requests", daemon=True).start()
    try:
        while (request := requests.get()) is not END:
            answer(request)
    finally:
        api.scans.close(cancel=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    default_root = {"win32": COMPUTER_ROOT, "darwin": "/"}.get(sys.platform)
    parser.add_argument("--root", default=default_root)
    parser.add_argument("--groups-helper", type=Path)
    args = parser.parse_args()
    folder = args.data_dir.expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".treex.lock").open("a") as lock:
        try:
            filesystem.lock_exclusive(lock)
        except OSError:
            parser.exit(1, "The data folder is already in use by another Treex window.\n")
        exclude = ()
        if sys.platform == "win32":
            filesystem.viewer_pid = os.getppid()
            exclude = (str(folder / ".runtime"),)
        api = TreexAPI(folder / "index.sqlite", args.root, exclude=exclude)
        links = None
        if sys.platform == "darwin" and args.groups_helper:
            from treex.applications.app_links_macos import AppLinks
            links = AppLinks(api, args.groups_helper)
        serve(api, folder / "preferences.json", links)


if __name__ == "__main__":
    main()
