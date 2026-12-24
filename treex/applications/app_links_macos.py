"""Coordinate explicit macOS application checks and access to the active report."""

import os
import platform
import subprocess
import time
from functools import cache
from pathlib import Path

from treex.storage.index_reader import APIError, Index

from treex.platforms import app_metadata_macos as app_metadata
from .app_catalog_macos import catalog_groups, indexed_apps, indexed_sizes
from .link_candidates_macos import LinkSearch, regular_path
from .link_folders import folder_previews
from .link_matching import name_matcher, vendor_evidence, words
from .link_report import GROUP_MINIMUM, PAGE_SIZE, LinkReport, Target, build_report, enrich_packages, ordered, path_label

__all__ = [
    "AppLinks", "GROUP_MINIMUM", "LinkReport", "PAGE_SIZE", "Target", "name_matcher", "vendor_evidence", "words",
]


@cache
def mac_system_info():
    try:
        cpu = subprocess.check_output(
            ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"],
            text=True, timeout=2, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        cpu = ""
    try:
        ram = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2, stderr=subprocess.DEVNULL))
    except (OSError, ValueError, subprocess.SubprocessError):
        ram = None
    return {"macOS": platform.mac_ver()[0], "cpu": cpu or platform.machine(), "arch": platform.machine(), "ram": ram}


class AppLinks:
    def __init__(self, api, helper, *, user_library=None, system_library=Path("/Library"),
                 system_var=Path("/private/var")):
        self.api = api
        self.helper = helper
        self.user_library = user_library or Path.home().resolve() / "Library"
        self.system_library = system_library
        self.system_var = system_var
        self.report = None
        self.catalog_cache = None

    def call_helper(self, operation, *args):
        return subprocess.run([self.helper, operation, *args], capture_output=True, timeout=15, check=False)

    def shared_ids(self, path):
        try:
            result = self.call_helper("--treex-app-groups", path)
        except (OSError, subprocess.TimeoutExpired):
            return set()
        if result.returncode:
            return set()
        return {value.casefold() for value in result.stdout.decode("utf-8", "replace").splitlines() if app_metadata.valid_id(value)}

    def catalog(self, generation, limit, offset, *, check=False):
        if generation is None:
            raise APIError(409, "index_changed", "The current index version is required.")
        with self.api.index.connect(generation) as db:
            if check or not self.catalog_cache or self.catalog_cache[0] != generation:
                if not check and not db.execute("SELECT 1 FROM sqlite_master WHERE name='app_metadata'").fetchone():
                    return {"items": [], "next_offset": None, "needs_check": True}
                groups, checked = catalog_groups(db, saved=not check)
                self.catalog_cache = generation, groups, time.time() if check else None, checked
        _, items, checked_at, _ = self.catalog_cache
        end = offset + limit
        return {"items": items[offset:end], "checked_at": checked_at,
                "next_offset": end if end < len(items) else None}

    ordered = staticmethod(ordered)

    def preview(self, node_id, generation, limit=PAGE_SIZE):
        if generation is None:
            raise APIError(409, "index_changed", "The current index version is required.")
        with self.api.index.connect(generation) as db:
            row = db.execute("SELECT path, type FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if row is None or row["type"] != "bundle":
            raise APIError(404, "appUnavailable", "The application is unavailable.")
        app = Path(os.fsdecode(row["path"]))
        try:
            info = app_metadata.app_info(app) if regular_path(app) else None
        except OSError:
            info = None
        if not info:
            raise APIError(404, "appUnavailable", "The application is unavailable.")
        identifier = info["CFBundleIdentifier"]
        names = [value for value in (info.get("CFBundleDisplayName"), info.get("CFBundleName"), app.stem)
                 if app_metadata.component(value)]
        self.report = None
        with self.api.index.connect(generation) as db:
            index = Index.meta(db)
            packages, indexed = {}, {}
            checked = self.catalog_cache[3] if self.catalog_cache and self.catalog_cache[0] == generation else None
            for entry, path, metadata, _ in indexed_apps(db, selected=(app, info), checked=checked):
                packages[path] = metadata
                if not entry["error"] and metadata["CFBundleIdentifier"].casefold() == identifier.casefold():
                    indexed[path] = {key: entry[key] for key in ("created", "modified", "file_count")}
        packages[app] = info
        peers = {path: meta for path, meta in packages.items()
                 if meta["CFBundleIdentifier"].casefold() == identifier.casefold()}
        coverage = {"root": index.get("root"), "errors": index.get("error_count"),
                    "links_read": 0, "links_unavailable": 0, "jobs_read": 0, "jobs_unavailable": 0}
        vendor, product_rank = vendor_evidence(identifier, names)
        search = LinkSearch(self.api.index, self.shared_ids, self.user_library, self.system_library, self.system_var)
        targets, skipped, sizes, partial = search.find(
            app, names, generation, packages, peers, coverage, vendor, product_rank,
        )
        if not targets or targets[0].path != app:
            raise APIError(404, "appUnavailable", "The application is unavailable.")
        pending = {key: target for key, target in targets.items() if key not in sizes}
        sizes.update(indexed_sizes(self.api.index, pending, generation, partial))
        self.report, groups = build_report(generation, targets, sizes, partial)
        enrich_packages(self.report, self.call_helper, identifier, peers, indexed, coverage)
        with self.api.index.connect(generation) as db:
            folders = folder_previews(db, self.report)
        system = dict(mac_system_info())
        try:
            system["filesystem"] = self.call_helper("--treex-volume-format", app).stdout.decode().strip()
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass
        return {"report": self.report.token, "name": names[0], "bundle_id": identifier,
                "version": app_metadata.app_version(info), "developer_key": vendor,
                "groups": groups, "folders": folders,
                "coverage": coverage, "checked_at": time.time(), "home": path_label(self.user_library.parent),
                "scanned_at": float(generation), "skipped": sorted(skipped), "system": system,
                **self.report.page(0, limit)}

    def active_report(self, report, generation):
        if not self.report or self.report.token != report or self.report.generation != generation:
            raise APIError(409, "index_changed", "Refresh the list of links.")
        with self.api.index.connect(generation):
            return self.report

    def reveal(self, report, key, generation):
        active = self.active_report(report, generation)
        if not 0 <= key < len(active.paths):
            raise APIError(404, "revealFailed", "The item is missing from the report.")
        return self.api.show_path(os.fspath(active.paths[key]))
