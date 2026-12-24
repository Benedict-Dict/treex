"""Order, group and paginate a stable snapshot of application links."""

import os
import re
import secrets
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from treex.indexing.paths import display_text, sqlite_text

from treex.platforms.app_metadata_macos import component
from .launch_jobs_macos import LaunchJob
from .package_facts_macos import snapshot


PAGE_SIZE = 60
GROUP_MINIMUM = 12
BUILD_FOLDERS = {"target", "node_modules", ".venv", "__pycache__", "build", ".gradle", "toolchains"}
NAME_CATEGORIES = {"matches", "words", "vendorMatches"}


def path_label(path):
    return display_text(sqlite_text(os.fspath(path)))


@dataclass(frozen=True)
class Target:
    category: str
    path: Path
    reason: str
    job: LaunchJob | None = None
    version: str | None = None
    identifier: str | None = None
    scope: str | None = None
    points_to: Path | None = None
    kind: str | None = None

    def json(self, key, size):
        item = {"id": key, "category": self.category, "path": path_label(self.path),
                "name": path_label(self.path.name), "size_total": size, "reason": self.reason}
        if self.identifier:
            item.update(version=self.version, bundle_id=self.identifier)
        if self.scope:
            item["scope"] = self.scope
        if self.points_to:
            item["points_to"] = path_label(self.points_to)
        if self.job:
            item["service"] = {
                "label": self.job.label,
                "program": path_label(self.job.program) if self.job.program else None,
                "scope": self.job.scope,
                "embedded": self.job.embedded,
                "run_at_load": self.job.run_at_load,
            }
        return item


def group_matches(order, targets, parents):
    """Keep groups contiguous in the frozen report for direct, bounded page reads."""
    buckets = defaultdict(list)
    roots = {}
    for key in order:
        target = targets[key]
        if target.category not in NAME_CATEGORIES or target.identifier:
            continue
        if key in parents:
            folder = roots.get(parents[key])
            if folder is None:
                continue
        else:
            folder = next((p for p in reversed(target.path.parents) if p.name in BUILD_FOLDERS), None)
            if folder is None:
                if target.kind not in ("file", "symlink"):
                    continue
                folder = target.path.parent
        roots[key] = folder
        buckets[folder].append(key)

    # Never separate a parent from a child that must stay visible (e.g. a package).
    for child, parent in parents.items():
        if parent in roots and child not in roots:
            buckets.pop(roots[parent], None)
    batches = [(path, keys) for path, keys in buckets.items() if len(keys) >= GROUP_MINIMUM]
    members = {key for _, keys in batches for key in keys}
    result = [key for key in order if key not in members]
    groups = []
    for path, keys in sorted(batches, key=lambda pair: (-len(pair[1]), pair[0])):
        reasons = Counter(targets[key].reason for key in keys)
        endings = Counter(targets[key].path.suffix.casefold() for key in keys if targets[key].kind == "file")
        extensions = [(suffix, count) for suffix, count in endings.most_common()
                      if count > 1 and re.fullmatch(r"\.[a-z0-9]{1,12}", suffix)][:4]
        groups.append({"path": path_label(path), "offset": len(result), "count": len(keys),
                       "reasons": dict(reasons), "extensions": extensions})
        result.extend(keys)
    return result, groups


def ordered(targets, sizes):
    # Present direct evidence before secondary matches. A child always follows its parent.
    priority = {"bundle": 0, "sameBundle": 1, "alias": 2, "bundleId": 3, "service": 3,
                "shared": 3, "receipt": 3, "serviceLabel": 5, "loginItem": 3, "vendor": 4, "name": 5, "normalized": 6, "word": 7}
    paths = {target.path: key for key, target in targets.items()}
    children = {}
    parents = {}
    for key, target in targets.items():
        parent = None
        if target.category in NAME_CATEGORIES:
            parent = next((paths[p] for p in target.path.parents if p in paths), None)
        if parent is not None:
            parents[key] = parent
        children.setdefault(parent, []).append(key)

    def sort_key(key):
        item = targets[key]
        scope = {None: 0, "user": 1, "other": 2, "system": 3}[item.scope]
        section = {"application": 0, "aliases": 1, "related": 2, "vendorMatches": 4,
                   "matches": 5, "words": 6}.get(item.category, 3)
        return section, scope, priority[item.reason], -(sizes[key] or 0), str(item.path).casefold()

    order = []
    stack = sorted(children.get(None, ()), key=sort_key, reverse=True)
    while stack:
        key = stack.pop()
        order.append(key)
        stack.extend(sorted(children.get(key, ()), key=sort_key, reverse=True))
    order, groups = group_matches(order, targets, parents)
    ids = {key: position for position, key in enumerate(order)}
    return order, {ids[key]: ids[parent] for key, parent in parents.items()}, groups


@dataclass
class LinkReport:
    token: str
    generation: str
    paths: list[Path]
    items: list[dict]

    def page(self, offset, limit):
        end = offset + limit
        return {"items": self.items[offset:end], "total": len(self.items),
                "next_offset": end if end < len(self.items) else None}


def build_report(generation, targets, sizes, partial):
    """Keep page membership stable until the next explicit check."""
    order, parents, groups = ordered(targets, sizes)
    report = LinkReport(secrets.token_urlsafe(16), generation, [targets[key].path for key in order],
                        [targets[key].json(i, sizes[key]) for i, key in enumerate(order)])
    for position, key in enumerate(order):
        if key in partial:
            report.items[position]["partial"] = True
    for key, parent in parents.items():
        report.items[key]["parent"] = parent
    return report, groups


def enrich_packages(report, call_helper, identifier, peers, indexed, coverage):
    rows = {path: row for path, row in zip(report.paths, report.items)
            if row["category"] == "application"}
    packages = {path: peers[path] for path in rows}
    facts, coverage["running"] = snapshot(call_helper, identifier, packages)
    for package, row in rows.items():
        build = peers[package].get("CFBundleVersion")
        row["package"] = {**indexed.get(package, {}), **facts[package],
                          "build": build if component(build) else None,
                          "links": 0, "services": 0, "run_at_load": 0, "login_items": 0}
    for item in report.items:
        job = item.get("service", {})
        target = item.get("points_to") or job.get("program")
        if item["reason"] == "loginItem":
            target = item["path"]
        if not target:
            continue
        path = Path(target)
        owner = rows.get(path) or next((rows[p] for p in path.parents if p in rows), None)
        if owner is None:
            continue
        item["package_id"] = owner["id"]
        detail = owner["package"]
        if item.get("points_to"):
            detail["links"] += 1
        elif job:
            detail["services"] += 1
            detail["run_at_load"] += int(job["run_at_load"])
        else:
            detail["login_items"] += 1
