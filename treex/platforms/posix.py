"""Filesystem operations shared by POSIX platforms."""

import errno
import os
from contextlib import contextmanager


def metadata(path, entry=None, *, dir_fd=None):
    if entry is not None:
        return entry.stat(follow_symlinks=False)
    if dir_fd is not None:
        return os.lstat(os.path.basename(path), dir_fd=dir_fd)
    return os.lstat(path)


def allocated_size(info):
    return info.st_blocks * 512


def excluded_paths(root, include_volumes):
    return ()


def is_bundle(name):
    return False


def is_hidden(name, info):
    return name.startswith(".")


def allow_deep_folders():
    """Raise the soft descriptor limit. The walk keeps two descriptors open per folder level."""
    import resource  # Not available on Windows, which imports other rules from this module.

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    # macOS can reject values above OPEN_MAX even when the hard limit is unlimited.
    wanted = 10240 if hard == resource.RLIM_INFINITY else min(10240, hard)
    if soft != resource.RLIM_INFINITY and soft < wanted:
        resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))


def lock_exclusive(file):
    """Lock an open file until it is closed. Raise OSError if another process holds it."""
    import fcntl  # Not available on Windows.

    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def publish_new(source, target):
    """Put a complete file in place without ever replacing an existing one."""
    try:
        os.link(source, target)
    except FileExistsError:
        raise
    except OSError:
        # FAT and exFAT have no hard links. Reserve the name first, so that a competing file is still kept.
        os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        try:
            os.replace(source, target)
        except BaseException:
            os.unlink(target)
            raise


@contextmanager
def open_directory(path, identity, parent_fd):
    fd = os.open(
        os.path.basename(path) if parent_fd is not None else path,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        dir_fd=parent_fd,
    )
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != identity:
            raise OSError(errno.ESTALE, os.strerror(errno.ESTALE))
        with os.scandir(fd) as entries:
            yield fd, entries
    finally:
        os.close(fd)
