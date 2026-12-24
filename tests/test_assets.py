"""Portable and native viewers must ship every resource their loaders expose."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from treex.api.assets import MANIFEST, load_manifest
from treex.api.assets import WEB

STATIC = {route: (entry["file"], entry["mime"]) for route, entry in load_manifest(WEB).items()}


PROJECT = WEB.parent
MAC_ONLY = {"/macos/app-links.css", "/macos/app-links.js"} | {
    "/" + path.relative_to(WEB).as_posix() for path in (WEB / "macos/app-links").glob("*.js")
}


class ViewerAssetsTests(unittest.TestCase):
    def test_native_and_shared_loaders_have_matching_routes_and_types(self):
        native = load_manifest(WEB, native_mac=True)
        shared = {route: (entry["file"], entry["mime"])
                  for route, entry in native.items() if route not in MAC_ONLY}
        self.assertEqual(STATIC, shared)
        self.assertEqual(set(native) - STATIC.keys(), MAC_ONLY)
        self.assertNotIn("/manifest.json", native)
        self.assertEqual(STATIC["/"], ("index.html", "text/html"))
        self.assertEqual(STATIC["/favicon.svg"], ("assets/favicon.svg", "image/svg+xml"))
        mime_types = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".html": "text/html"}
        files = {path.relative_to(WEB).as_posix() for path in WEB.rglob("*")
                 if path.is_file() and path.suffix in mime_types}
        self.assertEqual({entry["file"] for entry in native.values()}, files)
        for route, entry in native.items():
            self.assertEqual(entry["mime"], mime_types[Path(entry["file"]).suffix], route)

    def test_packaging_copies_the_actual_viewer_for_each_platform(self):
        source = json.loads((WEB / MANIFEST).read_text(encoding="utf-8"))
        for system in ("macos", "windows", "linux"):
            with self.subTest(system=system), tempfile.TemporaryDirectory() as output:
                subprocess.run([sys.executable, "-m", "treex.api.assets", output, system], check=True, cwd=PROJECT)
                root = Path(output)
                expected = {route: entry for route, entry in source.items()
                            if system == "macos" or route not in MAC_ONLY}
                self.assertEqual(json.loads((root / MANIFEST).read_text(encoding="utf-8")), expected)
                # The archive has to match a checkout on any system, so Windows may not add CRLF.
                self.assertNotIn(b"\r", (root / MANIFEST).read_bytes())
                files = {entry["file"] for entry in expected.values()}
                self.assertEqual({p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()},
                                 files | {MANIFEST})
                for name in files:
                    self.assertEqual((root / name).read_bytes(), (WEB / name).read_bytes())
