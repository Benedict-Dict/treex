"""Read the viewer allowlist and package the files for each desktop runtime."""

import argparse
import json
import re
import shutil
from pathlib import Path

from treex import PROJECT_ROOT

WEB = PROJECT_ROOT / "web"
MANIFEST = "manifest.json"
RELATIVE_PATH = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*")
MIME = re.compile(r"[a-z0-9.+-]+/[a-z0-9.+-]+")


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key in {MANIFEST}: {key}")
        result[key] = value
    return result


def load_manifest(folder, *, native_mac=False):
    data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
    if not isinstance(data, dict) or "/" not in data:
        raise ValueError(f"Missing viewer root in {MANIFEST}")
    routes = {}
    for route, asset in data.items():
        if route != "/" and (not route.startswith("/") or not RELATIVE_PATH.fullmatch(route[1:])):
            raise ValueError(f"Invalid viewer route: {route}")
        if route in (f"/{MANIFEST}", "/preferences", "/api") or route.startswith("/api/"):
            raise ValueError(f"Reserved viewer route: {route}")
        if not isinstance(asset, dict) or asset.keys() - {"file", "mime", "macOnly"}:
            raise ValueError(f"Invalid viewer entry: {route}")
        name, mime = asset.get("file"), asset.get("mime")
        if not isinstance(name, str) or not RELATIVE_PATH.fullmatch(name) or name.casefold() == MANIFEST:
            raise ValueError(f"Invalid viewer file for {route}: {name}")
        if not isinstance(mime, str) or not MIME.fullmatch(mime):
            raise ValueError(f"Invalid MIME type for {route}: {mime}")
        mac_only = asset.get("macOnly", False)
        if not isinstance(mac_only, bool) or (route == "/" and mac_only):
            raise ValueError(f"Invalid macOnly flag for {route}")
        if native_mac or not mac_only:
            routes[route] = asset
    return routes


def copy_web(source, destination, platform):
    routes = load_manifest(source, native_mac=platform == "macos")
    root = source.resolve()
    for asset in routes.values():
        name = asset["file"]
        path = root / name
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"Expected a regular viewer file without symlinks: {name}")
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    (destination / MANIFEST).write_text(json.dumps(routes, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("platform", choices=("macos", "windows", "linux"))
    args = parser.parse_args()
    copy_web(WEB, args.destination, args.platform)
