"""Walk filesystem entries and accumulate directory totals and hard links."""

import errno
import os
import stat
import sys
import time
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from treex.platforms import filesystem

from .models import COMPUTER_ROOT, STATE_SUFFIX, Progress
from .paths import display_text, sqlite_text
from .schema import INSERT_NODE, INSERT_NODE_WITH_IDENTITY

if sys.platform == "darwin":
    from treex.platforms.app_metadata_macos import app_info, app_version, display_name, plist_stamp


@dataclass
class Directory:
    path: str
    node_id: int | None
    error_node: int | None
    fd: int | None
    entries: Iterator[os.DirEntry]
    resources: ExitStack
    index_children: bool
    contains_output: bool
    device: int
    size_total: int = 0
    file_count: int = 0
    apparent_total: int = 0
    hard_links: dict = field(default_factory=dict)

    def add_directory(self, child):
        self.apparent_total += child.apparent_total
        self.file_count += child.file_count
        self.size_total += child.size_total
        larger, smaller = self.hard_links, child.hard_links
        if len(larger) < len(smaller):
            larger, smaller = smaller, larger
        for identity, size in smaller.items():
            if identity in larger:
                self.size_total -= size
            else:
                larger[identity] = size
        self.hard_links = larger

    def close(self):
        self.resources.close()


def node_type(name, mode):
    if stat.S_ISDIR(mode):
        return "bundle" if filesystem.is_bundle(name) else "dir"
    if stat.S_ISREG(mode):
        return "file"
    if stat.S_ISLNK(mode):
        return "symlink"
    return "other"


def dir_entry_type(entry):
    try:
        if entry.is_symlink():
            return "symlink"
        if entry.is_dir(follow_symlinks=False):
            return node_type(entry.name, stat.S_IFDIR)
        if entry.is_file(follow_symlinks=False):
            return "file"
    except OSError:
        pass
    return "other"


class Scanner:
    def __init__(self, db, root, destination, options, root_device, progress, *, partial=False, snapshot=False):
        filesystem.allow_deep_folders()
        self.db = db
        self.root = root
        output_directory = filesystem.metadata(str(destination.parent))
        self.output_directory = output_directory.st_dev, output_directory.st_ino
        self.output_path = None
        db_name = os.path.normcase(destination.name)
        self.output_files = {db_name + base + suffix for base in ("", STATE_SUFFIX)
                             for suffix in ("", "-journal", "-wal", "-shm")}
        self.output_prefix = f".{db_name}.treex-"
        self.options = options
        self.root_device = root_device
        self.progress = progress
        self.partial = partial
        self.snapshot = snapshot
        self.record_identity = not partial or db.execute("PRAGMA user_version").fetchone()[0] >= 5
        self.collect_apps = sys.platform == "darwin" and bool(db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='app_metadata'"
        ).fetchone())
        self.stamp_apps = self.collect_apps and any(
            row[1] == "plist_stamp" for row in db.execute("PRAGMA table_info(app_metadata)")
        )
        self.mounts = {}
        self.hidden_visits = Counter()
        self.excludes = {os.path.normcase(os.path.abspath(os.path.join(root, path))) for path in options.exclude}
        self.excludes.update(filesystem.excluded_paths(root, options.include_volumes))
        self.stack = []
        self.directories = set()
        self.visited = self.indexed = self.errors = self.access_errors = 0
        self.next_progress = 0

    def report(self, force=False, phase="scan"):
        if self.progress is None:
            return
        now = time.monotonic()
        if force or now >= self.next_progress:
            current = self.stack[-1].path if self.stack else self.root
            self.progress(Progress(self.visited, self.indexed, self.errors, self.access_errors, current, phase))
            self.next_progress = now + 0.25

    def scan_volumes(self, volumes):
        computer = self.insert(None, "Computer", COMPUTER_ROOT, "dir")
        self.visited += 1
        for path in volumes:
            self.root_device = None
            self.scan(None, path=path, parent_id=computer, kind_hint="dir")
        self.db.execute("""
            UPDATE nodes SET (size_total, file_count, apparent_total) = (
                SELECT COALESCE(SUM(size_total), 0), COALESCE(SUM(file_count), 0),
                       COALESCE(SUM(apparent_total), 0) FROM nodes WHERE parent_id = ?
            ) WHERE id = ?
        """, (computer, computer))

    def scan(self, root_stat, *, path=None, parent_id=None, parent_fd=None, kind_hint=None):
        path = self.root if path is None else path
        self.report(force=True)
        try:
            node_id = self.visit(os.path.basename(path) or path, path, None, metadata=root_stat,
                                 parent_id=parent_id, parent_fd=parent_fd, kind_hint=kind_hint)
            while self.stack:
                directory = self.stack[-1]
                try:
                    entry = next(directory.entries)
                except StopIteration:
                    self.finish_directory()
                    continue
                except OSError as error:
                    self.record_error(directory.error_node, directory.path, error)
                    self.finish_directory()
                    continue

                path = os.path.join(directory.path, entry.name)
                if os.path.normcase(path) in self.excludes:
                    continue
                if directory.contains_output:
                    name = os.path.normcase(entry.name)
                    if name in self.output_files or name.startswith(self.output_prefix):
                        continue
                self.visit(entry.name, path, directory, entry=entry)
                self.report()
        finally:
            while self.stack:
                self.stack.pop().close()
        self.db.executemany("UPDATE nodes SET hidden_visits = ? WHERE id = ?",
                            ((count, owner) for owner, count in self.hidden_visits.items()))
        self.report(force=True)
        return node_id

    def visit(self, name, path, parent, *, metadata=None, entry=None, parent_id=None, parent_fd=None, kind_hint=None):
        self.visited += 1
        visible = parent is None or parent.index_children
        error_node = parent.error_node if parent is not None else None
        if parent is not None:
            parent_id, parent_fd = parent.node_id, parent.fd
        if not visible:
            self.hidden_visits[error_node] += 1

        if metadata is None:
            try:
                metadata = (filesystem.metadata(path, dir_fd=parent_fd) if entry is None and parent_fd is not None
                            else filesystem.metadata(path, entry))
            except OSError as error:
                if visible:
                    kind = kind_hint if kind_hint is not None else dir_entry_type(entry)
                    error_node = self.insert(parent_id, name, path, kind)
                self.record_error(error_node, path, error)
                return error_node

        kind = node_type(name, metadata.st_mode)
        if self.root_device is None:
            self.root_device = metadata.st_dev
        directory = kind in ("dir", "bundle")
        size = 0 if directory else filesystem.allocated_size(metadata)
        number_of_files = int(kind == "file")
        node_id = None
        if visible:
            node_id = self.insert(parent_id, name, path, kind, metadata, size, number_of_files)
            error_node = node_id
            if directory and (parent is None or metadata.st_dev != parent.device):
                birth = getattr(metadata, "st_birthtime", None)
                self.mounts[path] = (f"{metadata.st_ino}:{birth}" if sys.platform == "darwin" and birth is not None
                                     else str(metadata.st_dev))

        if metadata.st_dev != self.root_device and not self.options.cross_devices:
            if node_id is not None:
                self.db.execute(
                    "UPDATE nodes SET skip_reason = 'device_boundary', size_total = 0, "
                    "file_count = 0, apparent_total = 0 WHERE id = ?",
                    (node_id,),
                )
            return node_id

        skip_reason = getattr(metadata, "skip_reason", None)
        if skip_reason and node_id is not None:
            self.db.execute("UPDATE nodes SET skip_reason = ? WHERE id = ?", (skip_reason, node_id))
        identity = metadata.st_dev, metadata.st_ino
        if directory:
            if skip_reason:
                return node_id
            if identity in self.directories or (self.partial and self.db.execute(
                "SELECT 1 FROM entry_identities WHERE kind IN ('dir', 'hidden_dir') AND device = ? AND inode = ? LIMIT 1",
                tuple(map(str, identity)),
            ).fetchone()):
                if node_id is not None:
                    self.db.execute("UPDATE nodes SET skip_reason = 'directory_alias' WHERE id = ?", (node_id,))
                return node_id

            try:
                with ExitStack() as resources:
                    fd, entries = resources.enter_context(
                        filesystem.open_directory(path, identity, parent_fd)
                    )
                    self.stack.append(Directory(
                        path, node_id, error_node, fd, entries, resources.pop_all(),
                        visible and (kind != "bundle" or self.options.follow_bundles),
                        identity == self.output_directory,
                        metadata.st_dev,
                    ))
            except OSError as error:
                self.record_error(error_node, path, error)
                return node_id

            self.directories.add(identity)
            if identity == self.output_directory:
                self.output_path = path
            self.remember_identity(error_node, "dir" if visible else "hidden_dir", identity, 0)
            return node_id

        if kind == "file":
            self.remember_identity(error_node, "file", identity, size)
            # Collapsed packages have no file rows. Retain the logical size and
            # name count only for hard links that can be resized via another path.
            if not visible and not self.snapshot and metadata.st_nlink > 1:
                self.db.execute("""
                    INSERT INTO hidden_links VALUES (?, ?, ?, ?, 1)
                    ON CONFLICT(node_id, device, inode) DO UPDATE SET names = names + 1
                """, (error_node, *map(str, identity), metadata.st_size))
            if self.partial and metadata.st_nlink > 1:
                self.db.execute("""
                    INSERT INTO retry_links(device, inode, new_logical) VALUES (?, ?, ?)
                    ON CONFLICT(device, inode) DO UPDATE SET new_logical = excluded.new_logical
                """, (*map(str, identity), metadata.st_size))
            # Visit only regular, in-scope plist entries of indexed bundles, even
            # when their descendants are collapsed. Folder snapshots omit this table.
            if (self.collect_apps and not skip_reason and name == "Info.plist" and len(self.stack) >= 2
                    and self.stack[-2].node_id is not None and path.endswith("/Contents/Info.plist")):
                bundle = Path(self.stack[-2].path)
                info = app_info(bundle)
                if info:
                    values = (self.stack[-2].node_id, info["CFBundleIdentifier"], display_name(info), app_version(info))
                    if self.stamp_apps:
                        self.db.execute("INSERT INTO app_metadata VALUES (?, ?, ?, ?, ?)", (*values, plist_stamp(metadata)))
                    else:
                        self.db.execute("INSERT INTO app_metadata VALUES (?, ?, ?, ?)", values)
        if parent is not None:
            if kind == "file" and metadata.st_nlink > 1:
                if identity in parent.hard_links:
                    size = 0
                else:
                    parent.hard_links[identity] = size
            parent.size_total += size
            parent.file_count += number_of_files
            parent.apparent_total += metadata.st_size
        return node_id

    def remember_identity(self, owner, kind, identity, size):
        # Only the main index can be retried. Snapshots still deduplicate hard
        # links in memory and store move keys, but never read this retry table.
        if self.snapshot:
            return
        self.db.execute("INSERT OR IGNORE INTO entry_identities VALUES (?, ?, ?, ?, ?)",
                        (owner, kind, *map(str, identity), size))

    def finish_directory(self):
        directory = self.stack.pop()
        directory.close()
        if directory.node_id is not None:
            self.db.execute(
                "UPDATE nodes SET size_total = ?, file_count = ?, apparent_total = ? WHERE id = ?",
                (directory.size_total, directory.file_count, directory.apparent_total, directory.node_id),
            )
        if self.stack:
            self.stack[-1].add_directory(directory)

    def insert(self, parent_id, name, path, kind, metadata=None, size=0, file_count=0):
        flags = getattr(metadata, "st_flags", None)
        hidden = filesystem.is_hidden(name, metadata)
        name_value = sqlite_text(name)
        apparent = getattr(metadata, "st_size", None)
        created = getattr(metadata, "st_birthtime", None)
        values = (
            parent_id, name_value, sqlite_text(path), kind, size, size, apparent, file_count,
            created, getattr(metadata, "st_mtime", None), getattr(metadata, "st_atime", None),
            getattr(metadata, "st_uid", None), getattr(metadata, "st_gid", None),
            getattr(metadata, "permissions", getattr(metadata, "st_mode", None)),
            hidden, flags, 0 if kind in ("dir", "bundle") else apparent, display_text(name_value).casefold(),
        )
        if self.record_identity:
            move_key = (f"{metadata.st_dev}:{metadata.st_ino}:{created}"
                        if kind == "file" and created is not None and metadata.st_ino and metadata.st_nlink == 1
                        else None)
            cursor = self.db.execute(INSERT_NODE_WITH_IDENTITY, (*values, move_key))
        else:
            cursor = self.db.execute(INSERT_NODE, values)
        self.indexed += 1
        return cursor.lastrowid

    def record_error(self, node_id, path, error):
        self.errors += 1
        denied = error.errno in (errno.EACCES, errno.EPERM)
        self.access_errors += denied
        message = f"{error.strerror or str(error)} (errno {error.errno})"
        display_path = path.encode("utf-8", "backslashreplace").decode("utf-8")
        if node_id is not None:
            self.db.execute(
                "UPDATE nodes SET error = COALESCE(error, ?), error_count = error_count + 1, "
                "access_error_count = access_error_count + ? WHERE id = ?",
                (f"{display_path}: {message}", denied, node_id),
            )
