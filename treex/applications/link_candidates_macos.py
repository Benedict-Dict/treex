"""Find macOS application links, keeping direct evidence ahead of name matches."""

import re
import stat
import subprocess
from pathlib import Path

from treex.platforms import app_metadata_macos as app_metadata
from .launch_jobs_macos import read_job
from .link_matching import developer_key, index_matches, words
from .link_report import Target, path_label
from .package_facts_macos import incoming_links


HOST_ID = r"(?:[0-9A-Fa-f]{12}|[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12})"
APP_AREAS = (
    ("support", "Application Support", True),
    ("preferences", "Preferences", False),
    ("caches", "Caches", True),
    ("logs", "Logs", True),
    ("containers", "Containers", False),
    ("savedState", "Saved Application State", False),
    ("webData", "HTTPStorages", False),
    ("webData", "WebKit", False),
    ("webData", "Cookies", False),
    ("scripts", "Application Scripts", False),
)
SUFFIXES = {
    "preferences": (".plist",),
    "savedState": (".savedState",),
    "webData": ("", ".binarycookies"),
    "logs": ("", ".log"),
}
RECEIPTS = Path("/private/var/db/receipts")
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,240}")


def receipt_paths(app):
    try:
        result = subprocess.run(["/usr/sbin/pkgutil", "--file-info", str(app)], capture_output=True,
                                timeout=4, encoding="utf-8", errors="replace", env={"LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode:
        return []
    return [RECEIPTS / (identifier + suffix)
            for identifier in re.findall(r"^pkgid: (.+)$", result.stdout, re.MULTILINE)
            if PACKAGE.fullmatch(identifier) for suffix in (".plist", ".bom")]


def regular_path(path):
    try:
        if path.parent.resolve(strict=True) != path.parent:
            return None
    except RuntimeError:
        return None
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)


class LinkSearch:
    """Collect evidence for one preview. The first accepted reason for a path wins."""

    def __init__(self, index, shared_ids, user_library, system_library, system_var):
        self.index = index
        self.shared_ids = shared_ids
        self.user_library = user_library
        self.system_library = system_library
        self.system_var = system_var
        self.targets = {}
        self.skipped = set()
        self.seen = set()
        self.sizes = {}
        self.partial = set()

    def find(self, app, names, generation, packages, peers, coverage, vendor, product_rank):
        info = packages[app]
        main_id = info["CFBundleIdentifier"].casefold()
        self.add_packages(app, info, peers, generation, coverage)
        ids, shared = self.collect_identifiers(app, peers, main_id)
        vendor_names = {value.casefold() for value in names} | {main_id.split(".")[-1]}
        self.add_library_paths(ids, vendor_names, vendor, product_rank)
        self.add_services(app, info, peers, ids, vendor_names, coverage)
        if shared:
            for path in self.entries(self.user_library / "Group Containers"):
                if path.name.casefold() in shared:
                    self.add("shared", path, reason="shared")
        matches = index_matches(self.index, names, generation, vendor)
        self.add_index_matches(matches, app, packages, peers, ids, vendor, product_rank)
        return self.targets, self.skipped, self.sizes, self.partial

    def add(self, category, path, *, job=None, indexed=False, reason="bundleId", metadata=None, scope=None,
            points_to=None, kind=None):
        if path in self.seen:
            return
        try:
            if indexed:
                path.lstat()
            elif not regular_path(path):
                return
        except FileNotFoundError:
            if indexed:
                self.skipped.add(path_label(path))
            return
        except (OSError, RuntimeError):
            self.skipped.add(path_label(path))
            return
        self.seen.add(path)
        key = len(self.targets)
        self.targets[key] = Target(
            category, path, reason, job=job, scope=scope, points_to=points_to, kind=kind,
            version=app_metadata.app_version(metadata) if metadata else None,
            identifier=metadata.get("CFBundleIdentifier") if metadata else None,
        )
        return key

    def entries(self, folder):
        try:
            if folder.resolve(strict=True) != folder:
                self.skipped.add(path_label(folder))
                return []
            return sorted(folder.iterdir(), key=lambda path: (path.name.casefold(), path.name))
        except FileNotFoundError:
            return []
        except (OSError, RuntimeError):
            self.skipped.add(path_label(folder))
            return []

    def add_packages(self, app, info, peers, generation, coverage):
        self.add("application", app, reason="bundle", metadata=info)
        for peer, metadata in peers.items():
            if peer != app:
                self.add("application", peer, reason="sameBundle", metadata=metadata)
        with self.index.connect(generation) as db:
            for link, destination, size in incoming_links(db, peers, coverage):
                key = self.add("aliases", link, indexed=True, reason="alias", points_to=destination)
                if key is not None:
                    self.sizes[key] = size
        for receipt in receipt_paths(app):
            self.add("receipts", receipt, reason="receipt")

    def collect_identifiers(self, app, peers, main_id):
        ids = {main_id}
        shared = self.shared_ids(app)
        for peer in peers:
            for path in self.entries(peer / "Contents/Library/LoginItems"):
                metadata = app_metadata.app_info(path)
                if metadata:
                    self.add("background", path, reason="loginItem", metadata=metadata)
                    ids.add(metadata["CFBundleIdentifier"].casefold())
                    shared.update(self.shared_ids(path))
        for path in self.entries(app / "Contents/PlugIns"):
            metadata = app_metadata.app_info(path, (".app", ".appex"))
            if metadata:
                ids.add(metadata["CFBundleIdentifier"].casefold())
                shared.update(self.shared_ids(path))
        return ids, shared

    def add_library_paths(self, ids, vendor_names, vendor, product_rank):
        def product_match(name):
            return name in vendor_names or any(name.endswith("." + key) for key in vendor_names)

        def known_log(name):
            return product_match(name.removesuffix(".log"))

        for library, areas in ((self.user_library, APP_AREAS), (self.system_library, APP_AREAS[:4])):
            for category, area, by_name in areas:
                accepted = {key + suffix for key in ids for suffix in SUFFIXES.get(category, ("",))}
                for path in self.entries(library / area):
                    name = path.name.casefold()
                    if name in accepted:
                        self.add(category, path)
                    elif (by_name and product_match(name)
                          or category == "logs" and known_log(name)
                          or category == "preferences" and name.endswith(".plist") and product_match(name[:-6])):
                        self.add(category, path, reason="name")
                    elif by_name and category != "logs" and (
                        name == vendor or any(name.startswith(key + ".") for key in vendor_names)
                    ) and path.is_dir():
                        for child in self.entries(path):
                            if name == vendor and product_rank(child.name):
                                self.add(category, child, reason="vendor")
                            elif child.name.casefold() in vendor_names:
                                self.add(category, child, reason="name")
        host_plist = re.compile(r"(.+)\." + HOST_ID + r"\.plist", re.IGNORECASE)
        for path in self.entries(self.user_library / "Preferences" / "ByHost"):
            match = host_plist.fullmatch(path.name)
            if match:
                key = match[1].casefold()
                if key in ids or product_match(key):
                    self.add("preferences", path, reason="bundleId" if key in ids else "name")
        for path in self.entries(self.system_var / "log"):
            if known_log(path.name.casefold()):
                self.add("logs", path, reason="name")
        for path in self.entries(self.system_var / "run"):
            if product_match(path.name.casefold()):
                self.add("runtime", path, indexed=True, reason="name")

    def add_services(self, app, info, peers, ids, vendor_names, coverage):
        helper_ids = info.get("SMPrivilegedExecutables")
        helper_ids = {key.casefold() for key in helper_ids if app_metadata.valid_id(key)} if isinstance(helper_ids, dict) else set()
        helper_paths = {path for path in self.entries(self.system_library / "PrivilegedHelperTools")
                        if path.name.casefold() in helper_ids}
        job_sources = [(self.user_library / "LaunchAgents", "user", None),
                       (self.system_library / "LaunchAgents", "global", None),
                       (self.system_library / "LaunchDaemons", "daemon", None)]
        for peer in peers:
            job_sources.extend([(peer / "Contents/Library/LaunchAgents", "user", peer),
                                (peer / "Contents/Library/LaunchDaemons", "daemon", peer)])
        aliases = ids | helper_ids | vendor_names
        for folder, scope, owner in job_sources:
            for path in self.entries(folder):
                if path.suffix.casefold() != ".plist":
                    continue
                job = read_job(path, owner or app, scope, embedded=owner is not None, helpers=helper_paths)
                if not job:
                    coverage["jobs_unavailable"] += 1
                    continue
                coverage["jobs_read"] += 1
                matched = any(re.fullmatch(re.escape(key) + r"(?:[._-](?:service|daemon|agent|helper))?", value)
                              for value in (job.label.casefold(), path.stem.casefold()) for key in aliases)
                linked = job.linked or (job.program and any(p in peers for p in job.program.parents))
                if linked or owner or matched:
                    self.add("background", path, job=job, reason="service" if linked or owner else "serviceLabel")
                    if linked and job.program in helper_paths:
                        self.add("background", job.program, reason="service")
        for path in sorted(helper_paths):
            self.add("background", path, reason="service")

    def location(self, path):
        if path.is_relative_to("/System") or path.is_relative_to(self.system_library):
            return "system"
        if path.is_relative_to(self.user_library.parent):
            return "user"
        return "other"

    def add_index_matches(self, matches, app, packages, peers, ids, vendor, product_rank):
        for path, reason, kind, size, incomplete in matches:
            if path in self.seen or any(parent in packages or parent == app for parent in path.parents):
                continue
            scope = None
            metadata = packages.get(path)
            destination = None
            if kind == "symlink" and path.suffix.casefold() == ".app":
                try:
                    resolved = path.resolve(strict=True)
                    if resolved in peers or resolved == app:
                        destination = resolved
                except (OSError, RuntimeError):
                    pass
            if destination:
                category, reason = "aliases", "alias"
            elif path.parent == RECEIPTS:
                category = "receipts"
            elif path.is_relative_to(self.system_var / "folders") and path.parent.name == "C" and path.name.casefold() in ids:
                category, reason = "caches", "bundleId"
            elif path.is_relative_to(self.system_var / "run") or path.is_relative_to(self.system_var.parent / "tmp"):
                category = "runtime"
            else:
                vendor_match = vendor and (vendor in words(path.name) or
                                           any(p.name.casefold() == vendor for p in path.parents))
                same_domain = metadata and vendor and developer_key(metadata["CFBundleIdentifier"]) == vendor
                independent = (vendor_match or same_domain) and product_rank(path.name)
                if independent and same_domain:
                    category, reason = "related", "vendor"
                elif independent and vendor_match and self.location(path) != "system":
                    category, reason = "vendorMatches", "vendor"
                else:
                    category = "words" if reason == "word" else "matches"
                    scope = self.location(path)
            key = self.add(category, path, indexed=True, reason=reason, metadata=metadata, scope=scope,
                           points_to=destination, kind=kind)
            if key is not None:
                self.sizes[key] = size
                if incomplete:
                    self.partial.add(key)
