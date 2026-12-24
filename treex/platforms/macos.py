"""macOS filesystem metadata and traversal defaults for Treex."""

import stat
import subprocess

from .posix import allocated_size, allow_deep_folders, lock_exclusive, metadata, open_directory, publish_new

DATA_VOLUME = "/System/Volumes/Data"

SYSTEM_EXCLUDES = (
    "/dev",
    "/Volumes",
    "/private/var/vm",
)

VOLUME_ALIASES_AND_SERVICES = (
    DATA_VOLUME,
    "/System/Volumes/Preboot",
    "/System/Volumes/Recovery",
    "/System/Volumes/Update",
    "/System/Volumes/VM",
    "/System/Volumes/iSCPreboot",
    "/System/Volumes/xarts",
    "/System/Volumes/Hardware",
)

BUNDLE_SUFFIXES = (
    ".app",
    ".appex",
    ".bundle",
    ".framework",
    ".kext",
    ".photoslibrary",
    ".plugin",
    ".xpc",
)


def excluded_paths(root, include_volumes):
    exclusions = set(SYSTEM_EXCLUDES)
    if include_volumes:
        exclusions.discard("/Volumes")
    if root == "/":
        exclusions.update(VOLUME_ALIASES_AND_SERVICES)
    return exclusions


def is_bundle(name):
    return name.lower().endswith(BUNDLE_SUFFIXES)


def is_hidden(name, info):
    return name.startswith(".") or bool(getattr(info, "st_flags", 0) & stat.UF_HIDDEN)


def reveal(path):
    """Select an existing path in Finder."""
    subprocess.run(["/usr/bin/open", "-R", path], check=True, timeout=5,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
