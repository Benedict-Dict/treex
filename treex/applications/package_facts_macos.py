"""Evidence collected once for packages with the selected bundle identifier."""

import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path


def timestamp(value):
    if type(value) in (float, int) and 0 < value < 253402300800:
        return value


def resolved(path):
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None


def resolved_absolute(value):
    return resolved(Path(value)) if isinstance(value, str) and value.startswith("/") else None


def main_program(package, info):
    name = info.get("CFBundleExecutable")
    if isinstance(name, str) and name not in ("", ".", "..") and "/" not in name and "\0" not in name:
        return package / "Contents" / "MacOS" / name


def snapshot(call_helper, identifier, packages):
    """Match instances by filesystem path, never by name or bundle ID alone."""
    facts = {package: {"instances": [], "state": "unknown"} for package in packages}
    try:
        result = call_helper("--treex-package-facts", identifier, *packages)
        data = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return facts, None
    if not isinstance(data, dict):
        return facts, None

    details = data.get("packages")
    if isinstance(details, list) and len(details) == len(packages):
        for package, detail in zip(packages, details):
            if not isinstance(detail, dict):
                continue
            team = detail.get("team")
            if isinstance(team, str) and re.fullmatch(r"[a-zA-Z0-9.-]{1,128}", team):
                facts[package]["team"] = team
            facts[package]["last_used"] = timestamp(detail.get("last_used"))

    checked = timestamp(data.get("checked"))
    if not checked or not isinstance(data.get("instances"), list):
        return facts, None
    executables = {}
    for package, info in packages.items():
        program = main_program(package, info)
        if program and (real := resolved(program)) and real.is_relative_to(package):
            executables[real] = package
    unmatched = 0
    for instance in data["instances"]:
        if not isinstance(instance, dict):
            unmatched += 1
            continue
        bundle = resolved_absolute(instance.get("bundle"))
        executable = resolved_absolute(instance.get("executable"))
        owner = executables.get(executable)
        package = bundle or owner
        if (package not in packages or (executable and not executable.is_relative_to(package))
                or (instance.get("executable") and executable is None)
                or (instance.get("bundle") and bundle is None)):
            unmatched += 1
            continue
        facts[package]["instances"].append({
            "executable": str(executable) if executable else None,
            "launched": timestamp(instance.get("launched")),
        })
    for detail in facts.values():
        if detail["instances"]:
            detail["state"] = "running"
        elif not unmatched:
            detail["state"] = "notFound"
    return facts, {"checked": checked, "unmatched": unmatched}


def incoming_links(db, packages, coverage):
    """Find even renamed links. Only resolve candidates that lead to a known package or program."""
    destinations = set(packages)
    for package, info in packages.items():
        program = main_program(package, info)
        if program and (real := resolved(program)) and real.is_relative_to(package):
            destinations.add(real)

    reverse = defaultdict(list)
    for raw, size in db.execute("""
        SELECT path, CASE WHEN error IS NULL AND skip_reason IS NULL THEN size_total END
        FROM nodes WHERE type = 'symlink'
    """):
        path = os.fsdecode(raw)
        try:
            target = os.readlink(path)
        except (OSError, ValueError):
            coverage["links_unavailable"] += 1
            continue
        coverage["links_read"] += 1
        absolute = os.path.normpath(os.path.join(os.path.dirname(path), target))
        reverse[absolute].append((path, size))

    pending = list(map(str, destinations))
    while pending:
        for path, size in reverse.pop(pending.pop(), ()):
            link = Path(path)
            destination = resolved(link)
            if destination not in destinations:
                coverage["links_unavailable"] += 1
                continue
            pending.append(path)
            if not any(parent in packages for parent in link.parents):
                yield link, destination, size
