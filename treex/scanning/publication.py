"""Validate destinations and publish complete index files atomically."""

import errno
import json
import os
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager, nullcontext, suppress
from pathlib import Path

from treex.indexing.paths import readonly_uri
from treex.indexing.schema import APPLICATION_ID, SCHEMA_VERSION
from treex.platforms import filesystem

BUSY = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)
MARKER = ".work"


def check_destination(destination, root_stat):
    try:
        info = filesystem.metadata(str(destination))
    except FileNotFoundError:
        return
    if root_stat is not None and os.path.samestat(root_stat, info):
        raise ValueError("The index and the scan root point to the same item.")
    if stat.S_ISREG(info.st_mode) and not getattr(info, "skip_reason", None):
        try:
            with closing(sqlite3.connect(readonly_uri(destination), uri=True)) as db:
                if db.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID:
                    if db.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                        raise ValueError(f"The index at {destination} was created by a newer version of Treex.")
                    return scan_generation(db)
        except sqlite3.Error:
            pass
    raise ValueError(f"The item at {destination} already exists and is not a Treex index.")


@contextmanager
def index_workfile(destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    prefix = f".{destination.name}.treex-"
    remove_leftovers(destination.parent, prefix)
    lock, marker = lock_marker(destination.parent, prefix)
    temporary = marker.removesuffix(MARKER)
    with lock:
        try:
            os.close(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            yield temporary
        finally:
            remove_working_files(Path(marker))
            lock.close()  # Windows cannot delete an open file.
            Path(marker).unlink(missing_ok=True)


def remove_working_files(marker):
    # SQLite adds its own suffixes to the name of the working file.
    stem = marker.name.removesuffix(MARKER)
    for name in os.listdir(marker.parent):
        if name.startswith(stem) and name != marker.name:
            (marker.parent / name).unlink(missing_ok=True)


def lock_marker(folder, prefix):
    """Hold a lock for as long as a working file is in use, so that no other scan removes it."""
    while True:
        fd, marker = tempfile.mkstemp(prefix=prefix, suffix=MARKER, dir=folder)
        lock = os.fdopen(fd, "r+b")
        try:
            filesystem.lock_exclusive(lock)
        except OSError as error:
            if error.errno in BUSY:  # Another scan took the new marker for a leftover.
                lock.close()
                continue
            # Without file locks leftovers are never removed, so the marker only reserves the name.
        if os.path.lexists(marker):
            return lock, marker
        lock.close()


def remove_leftovers(folder, prefix):
    """Delete the working files of scans that were killed. The system released their locks."""
    for name in os.listdir(folder):
        if not name.startswith(prefix) or not name.endswith(MARKER):
            continue
        marker = folder / name
        with suppress(OSError):
            with open(marker, "r+b", opener=open_regular) as lock:
                filesystem.lock_exclusive(lock)
                remove_working_files(marker)
            marker.unlink(missing_ok=True)


def open_regular(path, flags):
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))


def scan_generation(db):
    row = db.execute("SELECT value FROM meta WHERE key = 'scanned_at'").fetchone()
    if row is None:
        raise ValueError("The index has no scan time.")
    return json.loads(row[0])


def check_cancelled(cancelled):
    if cancelled is not None and cancelled():
        raise InterruptedError("The scan was stopped.")


@contextmanager
def publication_guard(destination):
    # Keep a stable lock file across index replacements. Unlinking it could
    # let another writer lock a different inode while the first is still held.
    marker = destination.with_name(f".{destination.name}.treex-publish.lock")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(marker, flags, 0o600), "r+b") as lock:
        try:
            filesystem.lock_exclusive(lock)
        except OSError as error:
            if error.errno in BUSY:
                raise ValueError("The index changed during the scan.") from error
            raise
        yield


def publish_index(temporary, destination, root_stat, publish_lock, cancelled, *, generation=None, begin_publish=None):
    with publish_lock if publish_lock is not None else nullcontext():
        check_cancelled(cancelled)
        if begin_publish is not None:
            begin_publish()
        if generation is not None:
            with publication_guard(destination):
                if check_destination(destination, root_stat) != generation:
                    raise ValueError("The index changed during the scan.")
                os.replace(temporary, destination)
            return
        # The first publication must never overwrite a concurrent winner.
        try:
            filesystem.publish_new(temporary, destination)
        except FileExistsError as error:
            raise ValueError("The index changed during the scan.") from error
