"""Read the same validated macOS package fields for scans and explicit checks."""

import os
import plistlib
import re
import stat
from xml.parsers.expat import ExpatError

APP_ID = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9_-]+)+")


def read_plist(path):
    try:
        if path.resolve(strict=True) != path:
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return None
            limit = 2 * 1024 * 1024
            raw = file.read(limit + 1)
        if len(raw) > limit:
            return None
        data = plistlib.loads(raw)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError, OverflowError, RuntimeError, plistlib.InvalidFileException, ExpatError):
        return None


def plist_stamp(info):
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def app_info(path, suffixes=(".app",)):
    if path.suffix.casefold() not in suffixes:
        return None
    info = read_plist(path / "Contents" / "Info.plist")
    if not info or not valid_id(info.get("CFBundleIdentifier")):
        return None
    if path.suffix.casefold() == ".app" and info.get("CFBundlePackageType", "APPL") != "APPL":
        return None
    return info


def valid_id(value):
    return isinstance(value, str) and bool(APP_ID.fullmatch(value))


def component(value):
    return (isinstance(value, str) and 0 < len(value) <= 255 and value not in (".", "..")
            and not re.search(r"[\ud800-\udfff]", value)
            and "/" not in value and "\x00" not in value)


def app_version(info):
    for key in ("CFBundleShortVersionString", "CFBundleVersion"):
        if component(info.get(key)):
            return info[key]


def display_name(info):
    return next((info[key] for key in ("CFBundleDisplayName", "CFBundleName") if component(info.get(key))), None)
