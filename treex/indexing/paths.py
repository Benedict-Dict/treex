"""Preserve filesystem paths across SQLite, display and error reporting."""

import errno
import os
import sys


def sqlite_text(value):
    """Store undecodable path bytes losslessly as a SQLite BLOB."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return os.fsencode(value)
    return value


def display_text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="backslashreplace")
    return value


def access_error(message):
    return bool(message and message.endswith((f" (errno {errno.EACCES})", f" (errno {errno.EPERM})")))


def sqlite_uri(path, mode):
    uri = path.as_uri()
    if sys.platform == "win32" and uri.startswith("file://") and not uri.startswith("file:///"):
        # SQLite needs an empty URI authority, even for a UNC path.
        uri = "file:////" + uri[len("file://"):]
    return uri + "?mode=" + mode


def readonly_uri(path):
    return sqlite_uri(path, "ro") + "&immutable=1"
