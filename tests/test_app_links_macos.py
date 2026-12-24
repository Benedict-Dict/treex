import json
import os
import plistlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from treex.api.routes import TreexAPI
from treex.storage.index_reader import APIError
from treex.scanning.scan import ScanOptions, build_index

if sys.platform == "darwin":
    from treex.applications.app_links_macos import AppLinks
    from treex.cli.desktop_backend import dispatch


@unittest.skipUnless(sys.platform == "darwin", "macOS application links")
class AppLinksTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.base = Path(storage.name).resolve()
        self.apps = self.base / "Apps"
        self.app = self.apps / "Example.app"
        info = self.app / "Contents" / "Info.plist"
        info.parent.mkdir(parents=True)
        info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "io.example.Editor", "CFBundleName": "Editor"}))
        (self.apps / "Fake.app").mkdir()
        self.library = self.base / "Library"
        self.cache = self.directory("Caches/io.example.Editor")
        self.possible = self.directory("Application Support/Editor")
        self.prefs = self.directory("Preferences/ByHost") / "io.example.Editor.12345678-ABCD-1234-ABCD-0123456789AB.plist"
        self.prefs.touch()
        self.shared = self.directory("Group Containers/TEAM012345.io.example.shared")
        self.unrelated = self.directory("Caches/io.example.Editor.Other")
        (self.library / "Caches" / "Editor").symlink_to(self.unrelated)
        self.db = self.base / "index.sqlite"
        result = build_index(ScanOptions(root=self.apps, db=self.db))
        self.generation = str(result["scanned_at"])
        self.api = TreexAPI(self.db, self.apps)
        self.preferences = self.base / "settings.json"
        self.links = AppLinks(self.api, self.base / "helper", user_library=self.library,
                                  system_library=self.base / "SystemLibrary", system_var=self.base / "var")
        helper = patch.object(self.links, "call_helper", side_effect=self.helper)
        helper.start()
        self.addCleanup(helper.stop)
        with self.api.index.connect() as db:
            self.ids = dict(db.execute("SELECT name, id FROM nodes"))

    def directory(self, path):
        result = self.library / path
        result.mkdir(parents=True)
        return result

    def helper(self, operation, path, *_):
        if operation == "--treex-package-facts":
            result = {"checked": 125, "packages": [{} for package in _], "instances": []}
            return subprocess.CompletedProcess([], 0, json.dumps(result).encode(), b"")
        if operation == "--treex-app-groups":
            return subprocess.CompletedProcess([], 0, b"TEAM012345.io.example.shared\n", b"")
        if operation == "--treex-volume-format":
            return subprocess.CompletedProcess([], 0, b"APFS", b"")
        self.fail(operation)

    def launch_job(self, path, *, relative=False):
        executable = self.app / "Contents" / "MacOS" / "worker"
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.touch()
        path.parent.mkdir(parents=True, exist_ok=True)
        command = {"BundleProgram": "Contents/MacOS/worker"} if relative else {"ProgramArguments": [str(executable)]}
        path.write_bytes(plistlib.dumps({"Label": "io.unrelated.label", "KeepAlive": True, **command}))
        return executable

    def get(self, target, generation=None):
        return dispatch(self.api, self.preferences,
                        {"method": "GET", "target": target, "generation": generation or self.generation},
                        self.links)[1]

    def check_links(self, target, generation=None):
        return dispatch(self.api, self.preferences,
                        {"method": "POST", "target": target, "generation": generation or self.generation},
                        self.links)[1]

    def preview(self):
        return self.check_links(f"/api/app-links?id={self.ids['Example.app']}")

    def test_deprecated_routes_are_absent(self):
        for endpoint in ("app-trash", "app-recheck", "app-leftovers", "app-retire",
                         "watch-start", "watch-status", "watch-stop", "watch-clear", "watch-history"):
            for method in ("GET", "POST"):
                with self.assertRaises(APIError) as caught:
                    dispatch(self.api, self.preferences, {"method": method, "target": "/api/" + endpoint}, self.links)
                self.assertEqual(caught.exception.status, 404)

    def test_reveal_requires_an_item_in_the_active_report(self):
        preview = self.preview()
        item = next(i for i in preview["items"] if i["path"] == str(self.cache))
        request = {"method": "POST", "generation": self.generation,
                   "target": f"/api/app-reveal?id={item['id']}&report={preview['report']}"}
        with patch.object(self.api, "show_path") as show:
            dispatch(self.api, self.preferences, request, self.links)
            show.assert_called_once_with(str(self.cache))
            self.preview()
            with self.assertRaises(APIError):
                dispatch(self.api, self.preferences, request, self.links)

    def test_review_finds_current_files_and_only_exposes_actions_for_apps(self):
        preview = self.preview()
        items = {Path(item["path"]): (item["category"], item["reason"]) for item in preview["items"]}
        self.assertEqual(items, {
            self.app: ("application", "bundle"),
            self.cache: ("caches", "bundleId"),
            self.possible: ("support", "name"),
            self.prefs: ("preferences", "bundleId"),
            self.shared: ("shared", "shared"),
        })
        self.assertTrue(self.get(f"/api/node?id={self.ids['Example.app']}")["is_app"])
        self.assertNotIn("is_app", self.get(f"/api/node?id={self.ids['Fake.app']}"))

    def test_navigation_uses_only_saved_package_metadata(self):
        with patch("treex.platforms.app_metadata_macos.app_info", side_effect=AssertionError("live plist")):
            self.assertTrue(self.get(f"/api/node?id={self.ids['Example.app']}")["is_app"])
            self.assertEqual(self.get("/api/apps")["items"][0]["display_name"], "Editor")
            with self.assertRaises(APIError):
                self.get(f"/api/app-links?id={self.ids['Example.app']}")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DROP TABLE app_metadata")
        self.links.catalog_cache = None
        self.assertTrue(self.get("/api/apps")["needs_check"])
        self.assertTrue(self.get(f"/api/node?id={self.ids['Example.app']}")["app_candidate"])
        page = self.check_links("/api/apps/check")
        self.assertIsNotNone(page["checked_at"])
        with patch("treex.platforms.app_metadata_macos.app_info", side_effect=AssertionError("live plist")):
            self.assertEqual(self.get("/api/apps"), page)

    def test_links_reuse_only_unchanged_unrelated_packages(self):
        from treex.platforms.app_metadata_macos import app_info
        others = [self.apps / f"Utility{i}.app" for i in range(19)]
        for i, app in enumerate(others):
            path = app / "Contents/Info.plist"
            path.parent.mkdir(parents=True)
            path.write_bytes(plistlib.dumps({"CFBundleIdentifier": f"org.example.Other{i}"}))
        self.reindex(self.apps)
        self.assertEqual(len(self.get("/api/apps")["items"]), 20)
        with patch("treex.platforms.app_metadata_macos.app_info", wraps=app_info) as read:
            self.preview()
        paths = [call.args[0] for call in read.call_args_list]
        self.assertEqual(paths.count(self.app), 1)
        self.assertFalse(set(paths).intersection(others))

        # A previously unrelated package can acquire the same ID, even at a different name.
        peer = others[-1]
        path = peer / "Contents/Info.plist"
        path.write_bytes(plistlib.dumps({"CFBundleIdentifier": "io.example.Editor", "CFBundleVersion": "23"}))
        report = self.preview()
        match = next(item for item in report["items"] if item.get("reason") == "sameBundle")
        self.assertEqual((match["path"], match["package"]["build"]), (str(peer), "23"))
        self.assertEqual(len(self.check_links("/api/apps/check")["items"]), 19)
        path.write_bytes(plistlib.dumps({"CFBundleIdentifier": "org.example.Other"}))
        with patch("treex.platforms.app_metadata_macos.app_info", wraps=app_info) as read:
            report = self.preview()
        self.assertFalse(any(item["reason"] == "sameBundle" for item in report["items"]))
        self.assertFalse({call.args[0] for call in read.call_args_list}.intersection(others[:-1]))

    def test_legacy_catalog_can_be_checked_and_reused_for_links(self):
        from treex.platforms.app_metadata_macos import app_info
        other = self.apps / "Utility.app"
        path = other / "Contents/Info.plist"
        path.parent.mkdir(parents=True)
        path.write_bytes(plistlib.dumps({"CFBundleIdentifier": "org.example.Utility"}))
        self.reindex(self.apps)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("ALTER TABLE app_metadata DROP COLUMN plist_stamp")
        with patch("treex.platforms.app_metadata_macos.app_info", wraps=app_info) as read:
            self.preview()
            read.assert_any_call(other)
            self.check_links("/api/apps/check")
            read.reset_mock()
            self.preview()
            self.assertNotIn(other, [call.args[0] for call in read.call_args_list])

    def test_new_package_version_needs_an_explicit_catalog_check(self):
        path = self.app / "Contents" / "Info.plist"
        path.write_bytes(plistlib.dumps({"CFBundleIdentifier": "io.example.Editor", "CFBundleName": "Changed",
                                         "CFBundleVersion": "23"}))
        self.assertEqual(self.get("/api/apps")["items"][0]["display_name"], "Editor")
        checked = self.check_links("/api/apps/check")
        self.assertEqual(checked["items"][0]["version"], "23")
        self.assertEqual(self.get("/api/apps"), checked)
        self.links.call_helper.assert_not_called()

    def test_catalog_lists_real_applications_and_preview_reports_indexed_sizes(self):
        cache_file = self.cache / "cached"
        cache_file.write_bytes(os.urandom(8192))
        result = build_index(ScanOptions(root=self.base, db=self.db))
        with self.api.index.connect() as db:
            row = db.execute("SELECT id, size_total FROM nodes WHERE path = ?", (str(self.cache),)).fetchone()
        apps = self.get("/api/apps?limit=1", str(result["scanned_at"]))
        self.assertEqual([(item["display_name"], item["path"]) for item in apps["items"]], [("Editor", str(self.app))])
        self.assertIsNone(apps["next_offset"])
        review = self.check_links(f"/api/app-links?id={apps['items'][0]['id']}", str(result["scanned_at"]))
        items = {item["path"]: item for item in review["items"]}
        self.assertEqual(items[str(self.cache)]["size_total"], row["size_total"])
        self.assertEqual(items[str(self.cache)]["reason"], "bundleId")
        self.assertEqual(items[str(self.possible)]["reason"], "name")

    def test_reveal_accepts_a_live_path_from_the_current_index(self):
        query = f"id={self.ids['Example.app']}"
        with patch("treex.platforms.macos.subprocess.run") as reveal:
            with self.assertRaises(APIError):
                self.api.reveal(query, None)
            with self.assertRaises(APIError):
                self.api.reveal(query, "1")
            reveal.assert_not_called()
            self.api.reveal(query, self.generation)
            self.assertEqual(reveal.call_args.args[0], ["/usr/bin/open", "-R", str(self.app)])

    def test_review_finds_vendor_cache_old_preferences_and_index_only_matches(self):
        nested = self.directory("Caches/Editor.ORG/Editor")
        old_pref = self.library / "Preferences" / "com.oldvendor.Editor.plist"
        old_pref.touch()
        logs = self.base / "var/log/Editor"
        logs.mkdir(parents=True)
        match = self.apps / "Editor Notes.txt"
        match.touch()
        self.generation = str(build_index(ScanOptions(root=self.apps, db=self.db))["scanned_at"])
        with self.api.index.connect() as db:
            self.ids = dict(db.execute("SELECT name, id FROM nodes"))
        preview = self.preview()
        items = {Path(item["path"]): (item["category"], item["reason"]) for item in preview["items"]}
        self.assertEqual(items[nested], ("caches", "name"))
        self.assertEqual(items[old_pref], ("preferences", "name"))
        self.assertEqual(items[logs], ("logs", "name"))
        self.assertEqual(items[match], ("matches", "name"))

    def test_embedded_service_uses_the_relative_bundle_program(self):
        path = self.app / "Contents/Library/LaunchDaemons/embedded.plist"
        executable = self.launch_job(path, relative=True)
        preview = self.preview()
        daemon = next(item for item in preview["items"] if item["category"] == "background")
        self.assertTrue(daemon["service"]["embedded"])
        self.assertEqual(Path(daemon["service"]["program"]), executable)

    def test_name_normalization(self):
        from treex.applications.app_links_macos import name_matcher, words
        self.assertEqual(words("PDFExpert_Pro-2026"), ["pdf", "expert", "pro", "2026"])
        rank, _ = name_matcher(["VisualStudioCode", "Code", "Fusion_Designer"])
        self.assertEqual(rank("visual-studio_code"), 2)
        self.assertEqual(rank("fusiondesigner.log"), 2)
        self.assertEqual(rank("fusion.cache"), 3)
        self.assertEqual(rank("code.txt"), 0)

    def test_normalized_and_word_matches_are_separate_and_ranked(self):
        info = self.app / "Contents" / "Info.plist"
        info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "io.example.Project", "CFBundleName": "FusionDesigner"}))
        for filename in ["Fusion.txt", "Fusion_Designer.data", "FusionDesigner.log"]:
            (self.apps / filename).touch()
        self.generation = str(build_index(ScanOptions(root=self.apps, db=self.db))["scanned_at"])
        with self.api.index.connect() as db:
            self.ids = dict(db.execute("SELECT name, id FROM nodes"))
        matches = self.preview()["items"]
        self.assertEqual([(i["category"], i["reason"]) for i in matches[1:]], [
            ("shared", "shared"), ("matches", "name"), ("matches", "normalized"), ("words", "word"),
        ])
        for item in matches:
            self.assertFalse(set(item) & {"inspect", "alternative", "disposition", "restriction", "can_retire"})

    def reindex(self, root):
        self.generation = str(build_index(ScanOptions(root=root, db=self.db))["scanned_at"])
        with self.api.index.connect() as db:
            self.ids = dict(db.execute("SELECT name, id FROM nodes"))

    def test_product_boundaries_and_vendor_hint(self):
        from treex.applications.app_links_macos import name_matcher
        rank, hints = name_matcher(["Fusion", "Autodesk Fusion", "Autodesk"], "autodesk")
        for value in ("Diffusion.plist", "Coldfusion", "Autodesk", "Autodesk Sketch", "confusion"):
            self.assertEqual(rank(value), 0, value)
        for value in ("Fusion360", "PDFusion", "Fusion_Notes", "RealityFusion.framework", "fusion-2026"):
            self.assertTrue(rank(value), value)
            self.assertTrue(any(term in value.casefold() for term in hints))

    def test_bundle_groups_symlink_related_and_nested_matches(self):
        def bundle(name, identifier):
            path = self.apps / name
            info = path / "Contents/Info.plist"
            info.parent.mkdir(parents=True)
            info.write_bytes(plistlib.dumps({"CFBundleIdentifier": identifier, "CFBundleShortVersionString": "1.2"}))
            return path

        peer = bundle("Renamed.app", "io.example.Editor")
        related = bundle("Editor Tool.app", "io.example.Tool")
        alias = self.apps / "Editor.app"
        alias.symlink_to(peer)
        support = self.directory("Application Support/example/Editor 360")
        nested = support / "EditorPanel.h"
        nested.touch()
        system = self.links.system_library / "SDK/Editor.txt"
        system.parent.mkdir(parents=True)
        system.touch()
        personal = self.base / "Editor.txt"
        personal.touch()
        self.reindex(self.base)
        apps = self.get("/api/apps")["items"]
        self.assertEqual({row["bundle_id"]: row["package_count"] for row in apps},
                         {"io.example.Editor": 2, "io.example.Tool": 1})
        report = self.preview()
        paths = {Path(item["path"]): item for item in report["items"]}
        self.assertEqual(report["developer_key"], "example")
        self.assertEqual(report["items"][0]["path"], str(self.app))
        self.assertEqual(paths[peer]["reason"], "sameBundle")
        self.assertEqual(paths[peer]["version"], "1.2")
        self.assertEqual(paths[related]["category"], "related")
        self.assertEqual(paths[alias]["points_to"], str(peer))
        self.assertEqual(paths[support]["reason"], "vendor")
        self.assertEqual(paths[nested]["parent"], paths[support]["id"])
        self.assertLess(paths[support]["id"], paths[nested]["id"])
        self.assertEqual(paths[personal]["scope"], "user")
        self.assertEqual(paths[system]["scope"], "system")

    def test_pages_keep_all_matches_and_expire_with_report_or_index(self):
        expected = {self.apps / f"Editor-{n}.txt" for n in range(105)}
        for path in expected:
            path.touch()
        self.reindex(self.apps)
        first = self.check_links(f"/api/app-links?id={self.ids['Example.app']}&limit=5")
        route = f"/api/app-links-page?report={first['report']}&offset="
        self.assertEqual(first["next_offset"], 5)
        items = first["items"].copy()
        page = first
        while page["next_offset"] is not None:
            page = self.get(route + str(page["next_offset"]) + "&limit=17")
            items.extend(page["items"])
        self.assertEqual([item["id"] for item in items], list(range(first["total"])))
        self.assertEqual(len({item["path"] for item in items}), first["total"])
        self.assertTrue(expected.issubset({Path(item["path"]) for item in items}))
        with patch.object(self.api, "show_path") as show:
            self.links.reveal(first["report"], items[-1]["id"], self.generation)
            show.assert_called_once_with(items[-1]["path"])
        for query in ("-1", "5&limit=0", "5&limit=201"):
            with self.assertRaises(APIError):
                self.get(route + query)
        newer = self.preview()
        with self.assertRaises(APIError):
            self.get(route + "5")
        generation = self.generation
        self.reindex(self.apps)
        with self.assertRaises(APIError):
            self.get(f"/api/app-links-page?report={newer['report']}&offset=5", generation)

    def test_once_per_report_matches_running_executable_and_keeps_index_metadata(self):
        info = self.app / "Contents/Info.plist"
        metadata = plistlib.loads(info.read_bytes())
        metadata.update(CFBundleVersion="45", CFBundleShortVersionString="1.0", CFBundleExecutable="Example")
        info.write_bytes(plistlib.dumps(metadata))
        executable = self.app / "Contents/MacOS/Example"
        executable.parent.mkdir()
        executable.touch()
        self.reindex(self.apps)
        checks = []

        def helper(operation, *args):
            if operation != "--treex-package-facts":
                return self.helper(operation, *args)
            checks.append(args)
            data = {"packages": [{"team": "TEAM012345", "last_used": 101}], "checked": 125,
                    "instances": [{"executable": str(executable), "launched": 116},
                                  {"bundle": str(self.app), "executable": str(executable)}]}
            return subprocess.CompletedProcess([], 0, json.dumps(data).encode(), b"")

        with patch.object(self.links, "call_helper", side_effect=helper):
            self.get("/api/apps")
            self.assertFalse(checks)
            report = self.check_links(f"/api/app-links?id={self.ids['Example.app']}&limit=1")
            self.get(f"/api/app-links-page?report={report['report']}&offset=1")
        self.assertEqual(checks, [("io.example.Editor", self.app)])
        item = report["items"][0]
        self.assertEqual(item["version"], "1.0")
        pkg = item["package"]
        self.assertEqual(pkg["build"], "45")
        self.assertEqual(pkg["team"], "TEAM012345")
        self.assertEqual(pkg["file_count"], 2)
        self.assertIsNotNone(pkg["created"])
        self.assertIsNotNone(pkg["modified"])
        self.assertEqual(pkg["last_used"], 101)
        self.assertEqual(pkg["state"], "running")
        self.assertEqual([x["launched"] for x in pkg["instances"]], [116, None])
        self.assertEqual(report["coverage"]["running"], {"checked": 125, "unmatched": 0})

    def test_missing_and_unresolved_running_data_are_distinct_from_no_instances(self):
        from treex.applications.package_facts_macos import snapshot
        packages = {self.app: {}}
        for data in (b"", b"invalid", b"{}", b'{"checked": 1, "instances": null}'):
            facts, status = snapshot(lambda *args: subprocess.CompletedProcess([], 0, data), "io.example.Editor", packages)
            self.assertIsNone(status)
            self.assertEqual(facts[self.app]["state"], "unknown")
        external = self.apps / "Fake.app"
        data = {"checked": 2, "instances": [{"bundle": str(external)}, {},
                 {"bundle": str(self.app), "executable": str(external)}]}
        facts, status = snapshot(lambda *args: subprocess.CompletedProcess([], 0, json.dumps(data).encode()),
                                 "io.example.Editor", packages)
        self.assertEqual(status["unmatched"], 3)
        self.assertEqual(facts[self.app]["state"], "unknown")
        self.assertNotIn(str(external), str(facts))
        pkg = self.preview()["items"][0]["package"]
        self.assertEqual(pkg["state"], "notFound")
        self.assertIsNone(pkg["last_used"])

    def test_incoming_links_by_target_and_startup_evidence_belong_to_peer(self):
        peer = self.apps / "Renamed.app"
        program = peer / "Contents/MacOS/runner"
        program.parent.mkdir(parents=True)
        program.touch()
        (peer / "Contents/Info.plist").write_bytes(plistlib.dumps(
            {"CFBundleIdentifier": "io.example.Editor", "CFBundleExecutable": "runner"}))
        login = peer / "Contents/Library/LoginItems/Worker.app/Contents/Info.plist"
        login.parent.mkdir(parents=True)
        login.write_bytes(plistlib.dumps({"CFBundleIdentifier": "io.example.Worker"}))
        for name, target in [("First", peer.name), ("Second", "First"), ("Third", program),
                             ("Loop", "Loop"), ("Gone", peer)]:
            (self.apps / name).symlink_to(target)
        jobs = self.directory("LaunchAgents")
        (jobs / "vendor.plist").write_bytes(plistlib.dumps({
            "Label": "io.unrelated.worker", "RunAtLoad": True, "ProgramArguments": [str(program), "private-value"]}))
        (jobs / "unreadable.plist").write_bytes(b"bad")
        (jobs / "byname.plist").write_bytes(plistlib.dumps({"Label": "io.example.Editor", "Program": "/bin/true"}))
        self.reindex(self.apps)
        (self.apps / "Gone").unlink()
        report = self.preview()
        paths = {Path(item["path"]): item for item in report["items"]}
        pkg = paths[peer]["package"]
        self.assertEqual((pkg["links"], pkg["services"], pkg["run_at_load"], pkg["login_items"]), (3, 1, 1, 1))
        self.assertEqual(paths[self.app]["package"]["services"], 0)
        self.assertEqual(paths[self.apps / "Second"]["points_to"], str(peer))
        self.assertEqual(paths[self.apps / "Third"]["points_to"], str(program))
        self.assertEqual(paths[jobs / "vendor.plist"]["package_id"], paths[peer]["id"])
        self.assertNotIn("package_id", paths[jobs / "byname.plist"])
        self.assertNotIn("private-value", str(report))
        self.assertEqual(report["coverage"]["links_unavailable"], 1)
        self.assertEqual(report["coverage"]["jobs_unavailable"], 1)
        self.assertEqual(report["coverage"]["jobs_read"], 2)

    def test_short_names_require_separators_even_with_other_aliases(self):
        from treex.applications.app_links_macos import name_matcher
        for names in (["UTM"], ["UTM", "VirtualMachine"]):
            rank, hints = name_matcher(names, "utmapp")
            self.assertIn("utm", hints)
            for name in ("UTM", "utm.dmg", "org.utmapp.UTM", "copy_UTM-5"):
                self.assertEqual(rank(name), 1, name)
            for name in ("7utm09agi58lb.o", "123UTM456", "MyUTMFile", "UTM2", "u_t_m", "outputmap"):
                self.assertEqual(rank(name), 0, name)

    def test_vendor_cannot_corroborate_its_own_name(self):
        from treex.applications.app_links_macos import vendor_evidence
        self.assertIsNone(vendor_evidence("com.docker.docker", ["Docker", "DOCKER"])[0])
        self.assertIsNone(vendor_evidence("org.foobar.app", ["Foo_Bar"])[0])
        vendor, rank = vendor_evidence("com.example.editor", ["Example", "Editor"])
        self.assertEqual(vendor, "example")
        self.assertFalse(rank("example.log"))
        self.assertTrue(rank("editor.log"))
        info = self.app / "Contents/Info.plist"
        info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.example", "CFBundleName": "Example"}))
        (self.apps / "ExamplePlugin.js").touch()
        (self.apps / "example.txt").touch()
        self.reindex(self.apps)
        report = self.preview()
        self.assertIsNone(report["developer_key"])
        items = {item["name"]: item for item in report["items"]}
        self.assertEqual(items["ExamplePlugin.js"]["reason"], "normalized")
        self.assertEqual(items["example.txt"]["reason"], "name")
        self.assertFalse(any(item["reason"] == "vendor" for item in report["items"]))

    def test_folder_breakdown_uses_frozen_index_across_pages_and_all_depths(self):
        nested = self.cache / "Editor records"
        deep = nested / "second/third/beyond"
        deep.mkdir(parents=True)
        for path in (self.cache / "private.MP4", deep / "another.mp4", nested / ".hidden"):
            path.write_bytes(os.urandom(8192))
        (deep / "alias.txt").symlink_to(self.cache / "private.MP4")
        self.reindex(self.base)
        (deep / "later.png").write_bytes(b"later")
        self.assertEqual(self.preview()["folders"]["items"], [])
        with patch("treex.applications.link_folders.MIN_SIZE", 1):
            report = self.check_links(f"/api/app-links?id={self.ids['Example.app']}&limit=1")
        folder, = report["folders"]["items"]
        self.assertEqual(folder["path"], str(self.cache))
        self.assertGreaterEqual(folder["id"], 1)
        self.assertEqual(folder["file_count"], 3)
        self.assertEqual(folder["direct"]["file_count"], 1)
        child, = folder["children"]
        self.assertEqual(child["file_count"], 2)
        self.assertEqual(child["children"][0]["children"][0]["omitted"], 1)
        self.assertEqual({e["extension"]: e["file_count"] for e in folder["extensions"]}, {".mp4": 2, "": 1})
        self.assertEqual(folder["extensions"][0]["size_total"], 2 * folder["direct"]["size_total"])
        self.assertNotIn("private.MP4", str(folder))
        self.assertNotIn("beyond", str(folder))
        with patch.object(self.api, "show_path") as show:
            self.links.reveal(report["report"], folder["id"], self.generation)
            show.assert_called_once_with(str(self.cache))

    def test_folder_preview_bounds_and_missing_extension_coverage(self):
        for i in range(7):
            folder = self.cache / str(i)
            folder.mkdir()
            (folder / f"private.ext{i}").write_bytes(os.urandom(8192 * (i + 1)))
        package = self.cache / "Hidden.app"
        package.mkdir()
        (package / "private.pdf").write_bytes(os.urandom(4096))
        (self.possible / "other.txt").write_bytes(os.urandom(4096))
        self.reindex(self.base)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE nodes SET error = 'unavailable' WHERE path = ?", (str(self.cache / "0"),))
            db.commit()
        with patch("treex.applications.link_folders.MIN_SIZE", 1), patch("treex.applications.link_folders.ROOT_LIMIT", 1), patch("treex.applications.link_folders.EXTENSION_LIMIT", 2):
            report = self.preview()
            folders = report["folders"]
        self.assertTrue(next(item for item in report["items"] if item["path"] == str(self.cache))["partial"])
        self.assertTrue(folders["items"][0]["partial"])
        self.assertEqual(folders["omitted"], 1)
        folder, = folders["items"]
        self.assertEqual(folder["issues"], 1)
        self.assertEqual(folder["file_count"], 8)
        self.assertEqual(folder["omitted"], 3)
        self.assertEqual([n["name"] for n in folder["children"]], list("65432"))
        self.assertEqual([e["extension"] for e in folder["extensions"]], [".ext6", ".ext5", None])
        self.assertEqual(sum(e["file_count"] for e in folder["extensions"]), 7)
        self.assertEqual(folder["extensions"][-1]["file_count"], 5)

    def test_mass_matches_are_contiguous_across_pages_and_preserve_paths(self):
        from treex.applications.app_links_macos import GROUP_MINIMUM
        batch = self.apps / "project/target"
        expected = set()
        for directory in ("deps", "incremental"):
            folder = batch / directory
            folder.mkdir(parents=True)
            for n in range(63):
                item = folder / f"editor-{n}.o"
                item.touch()
                expected.add(str(item))
        for dirname, count in (("few", GROUP_MINIMUM - 1), ("many", GROUP_MINIMUM)):
            folder = self.apps / dirname
            folder.mkdir()
            for n in range(count):
                (folder / f"EditorFile{n}.txt").touch()
        self.reindex(self.apps)
        report = self.check_links(f"/api/app-links?id={self.ids['Example.app']}&limit=1")
        self.assertEqual(report["items"][0]["category"], "application")
        first, second = report["groups"]
        self.assertEqual(first["path"], str(batch))
        self.assertEqual(first["reasons"], {"name": 126})
        self.assertEqual(first["extensions"], [(".o", 126)])
        self.assertEqual(second["count"], GROUP_MINIMUM)
        self.assertEqual(second["offset"], first["offset"] + first["count"])
        self.assertEqual(second["offset"] + second["count"], report["total"])
        route = f"/api/app-links-page?report={report['report']}&offset="
        seen = []
        for offset in range(first["offset"], second["offset"], 60):
            limit = min(60, second["offset"] - offset)
            seen.extend(self.get(route + str(offset) + "&limit=" + str(limit))["items"])
        self.assertEqual([item["id"] for item in seen], list(range(first["offset"], second["offset"])))
        self.assertEqual({item["path"] for item in seen}, expected)
        with patch.object(self.api, "show_path") as show:
            self.links.reveal(report["report"], seen[-1]["id"], self.generation)
            show.assert_called_once_with(seen[-1]["path"])
        self.preview()
        with self.assertRaises(APIError):
            self.get(route + str(first["offset"]))

    def test_grouping_keeps_exact_links_visible_and_parent_order_intact(self):
        from treex.applications.app_links_macos import Target, GROUP_MINIMUM
        folder = self.base / "target"
        targets = {0: Target("caches", folder / "io.example.Editor", "bundleId"),
                   1: Target("matches", folder / "Editor", "name", kind="dir")}
        for i in range(GROUP_MINIMUM):
            targets[i + 2] = Target("matches", folder / "Editor" / f"Editor_{i}.o", "name", kind="file")
        order, parents, groups = AppLinks.ordered(targets, dict.fromkeys(targets, 1))
        self.assertEqual(order[:2], [0, 1])
        self.assertEqual(groups[0]["offset"], 1)
        self.assertEqual(groups[0]["count"], GROUP_MINIMUM + 1)
        self.assertTrue(all(parents[i] == 1 for i in range(2, len(order))))
