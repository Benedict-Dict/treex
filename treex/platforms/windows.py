"""Win32 metadata and directory traversal without reading file contents."""

import ctypes as C
import errno
import os
import stat
import time
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as W
from dataclasses import dataclass

from .posix import excluded_paths, is_bundle

FILE_READ_ATTRIBUTES = 0x80
FILE_LIST_DIRECTORY = 1
FILE_SHARE_READ_WRITE = 3
FILE_SHARE_DELETE = 4
OPEN_EXISTING = 3
DRIVE_FIXED = 3
FILE_STANDARD_INFO = 1
FILE_COMPRESSION_INFO = 8
FILE_ATTRIBUTE_TAG_INFO = 9
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
NAME_SURROGATE = 0x20000000
INVALID_HANDLE = W.HANDLE(-1).value
FILETIME_EPOCH = 116444736000000000


class HandleInfo(C.Structure):
    _fields_ = [
        ("attributes", W.DWORD), ("created", W.FILETIME),
        ("accessed", W.FILETIME), ("modified", W.FILETIME),
        ("volume", W.DWORD), ("size_high", W.DWORD), ("size_low", W.DWORD),
        ("links", W.DWORD), ("index_high", W.DWORD), ("index_low", W.DWORD),
    ]

    @property
    def identity(self):
        return self.volume, (self.index_high << 32) | self.index_low


class StandardInfo(C.Structure):
    _fields_ = [
        ("allocation", C.c_longlong), ("end_of_file", C.c_longlong),
        ("links", W.DWORD), ("delete_pending", W.BYTE), ("directory", W.BYTE),
    ]


class CompressionInfo(C.Structure):
    _fields_ = [("compressed_size", C.c_longlong), ("format", W.WORD), ("shifts_and_reserved", W.BYTE * 6)]


class AttributeTagInfo(C.Structure):
    _fields_ = [("attributes", W.DWORD), ("tag", W.DWORD)]


kernel = C.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
kernel.CreateFileW.restype = W.HANDLE
kernel.CloseHandle.argtypes = [W.HANDLE]
kernel.CloseHandle.restype = W.BOOL
kernel.GetFileInformationByHandle.argtypes = [W.HANDLE, C.POINTER(HandleInfo)]
kernel.GetFileInformationByHandle.restype = W.BOOL
kernel.GetFileInformationByHandleEx.argtypes = [W.HANDLE, C.c_int, W.LPVOID, W.DWORD]
kernel.GetFileInformationByHandleEx.restype = W.BOOL
kernel.GetLogicalDriveStringsW.argtypes = [W.DWORD, W.LPWSTR]
kernel.GetLogicalDriveStringsW.restype = W.DWORD
kernel.GetDriveTypeW.argtypes = [W.LPCWSTR]
kernel.GetDriveTypeW.restype = W.UINT
kernel.GetVolumeNameForVolumeMountPointW.argtypes = [W.LPCWSTR, W.LPWSTR, W.DWORD]
kernel.GetVolumeNameForVolumeMountPointW.restype = W.BOOL


def local_roots():
    """Enumerate fixed local volumes once, even if a volume has several letters."""
    capacity = kernel.GetLogicalDriveStringsW(0, None)
    while capacity:
        paths = C.create_unicode_buffer(capacity)
        length = kernel.GetLogicalDriveStringsW(capacity, paths)
        if not length:
            break
        if length < capacity:
            volumes = {}
            name = C.create_unicode_buffer(64)
            for path in paths[:length].split("\0"):
                if not path or kernel.GetDriveTypeW(path) != DRIVE_FIXED:
                    continue
                found = kernel.GetVolumeNameForVolumeMountPointW(path, name, len(name))
                volumes.setdefault(name.value.casefold() if found else path, path)
            return list(volumes.values())
        capacity = length + 1
    raise C.WinError(C.get_last_error())


viewer_pid = None


def _focus_explorer(path):
    """Activate the selected folder only while our viewer still has focus."""
    if viewer_pid is None:
        return
    user = C.WinDLL("user32")
    user.GetForegroundWindow.restype = W.HWND
    user.GetShellWindow.restype = W.HWND
    user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    user.FindWindowExW.argtypes = [W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR]
    user.FindWindowExW.restype = W.HWND
    user.IsWindowVisible.argtypes = [W.HWND]
    user.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    user.SetForegroundWindow.argtypes = [W.HWND]
    user.BringWindowToTop.argtypes = [W.HWND]
    user.AttachThreadInput.argtypes = [W.DWORD, W.DWORD, W.BOOL]
    foreground = user.GetForegroundWindow()
    owner = W.DWORD()
    thread = user.GetWindowThreadProcessId(foreground, C.byref(owner))
    if not thread or owner.value != viewer_pid:
        return

    shell_pid = W.DWORD()
    if not user.GetWindowThreadProcessId(user.GetShellWindow(), C.byref(shell_pid)):
        return

    # Explorer creates its window asynchronously. Only consider its frontmost folder.
    folder = os.path.dirname(path)
    names = (folder, os.path.basename(folder))
    title = C.create_unicode_buffer(1024)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if user.GetForegroundWindow() != foreground:
            return
        window = user.FindWindowExW(None, None, "CabinetWClass", None)
        if window and user.IsWindowVisible(window) and user.GetWindowTextW(window, title, len(title)):
            if any(name and (title.value == name or title.value.startswith(name + " - ")) for name in names):
                break
        time.sleep(0.05)
    else:
        return

    target = user.GetWindowThreadProcessId(window, C.byref(owner))
    if not target or owner.value != shell_pid.value:
        return
    current = kernel.GetCurrentThreadId()
    with ExitStack() as cleanup:
        for tid in (thread, target):
            if not user.AttachThreadInput(current, tid, True):
                return
            cleanup.callback(user.AttachThreadInput, current, tid, False)
        if user.GetForegroundWindow() == foreground:
            user.BringWindowToTop(window)
            user.SetForegroundWindow(window)


def reveal(path):
    """Ask Explorer to select a filesystem item by its Shell identifier."""
    ole = C.OleDLL("ole32")
    memory = C.WinDLL("ole32")
    shell = C.OleDLL("shell32")
    ole.CoInitializeEx.argtypes = [C.c_void_p, W.DWORD]
    memory.CoTaskMemFree.argtypes = [C.c_void_p]
    memory.CoTaskMemFree.restype = None
    memory.CoUninitialize.argtypes = []
    memory.CoUninitialize.restype = None
    shell.SHParseDisplayName.argtypes = [W.LPCWSTR, C.c_void_p, C.POINTER(C.c_void_p), W.DWORD, C.c_void_p]
    shell.SHOpenFolderAndSelectItems.argtypes = [C.c_void_p, W.UINT, C.c_void_p, W.DWORD]
    ole.CoInitializeEx(None, 2)
    item = C.c_void_p()
    try:
        shell.SHParseDisplayName(path, None, C.byref(item), 0, None)
        shell.SHOpenFolderAndSelectItems(item, 0, None, 0)
        _focus_explorer(path)
    finally:
        if item:
            memory.CoTaskMemFree(item)
        memory.CoUninitialize()


@dataclass(frozen=True)
class Metadata:
    st_dev: int
    st_ino: int
    st_mode: int
    st_size: int
    st_nlink: int
    st_birthtime: float | None
    st_mtime: float | None
    st_atime: float | None
    st_flags: int
    allocation: int
    skip_reason: str | None
    permissions = None  # POSIX permission bits do not describe Windows ACLs.


def native_path(path):
    if path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def unix_time(value):
    ticks = (value.dwHighDateTime << 32) | value.dwLowDateTime
    return (ticks - FILETIME_EPOCH) / 10_000_000 if ticks else None


@contextmanager
def open_handle(path, *, list_directory=False):
    access = FILE_READ_ATTRIBUTES
    share = FILE_SHARE_READ_WRITE | FILE_SHARE_DELETE
    if list_directory:
        # Keep the directory in place while its path is being enumerated.
        access |= FILE_LIST_DIRECTORY
        share = FILE_SHARE_READ_WRITE
    handle = kernel.CreateFileW(
        native_path(path), access, share, None, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle == INVALID_HANDLE:
        raise C.WinError(C.get_last_error())
    try:
        yield handle
    finally:
        kernel.CloseHandle(handle)


def handle_info(handle):
    info = HandleInfo()
    if not kernel.GetFileInformationByHandle(handle, C.byref(info)):
        raise C.WinError(C.get_last_error())
    return info


def query_info(handle, category, info):
    if not kernel.GetFileInformationByHandleEx(handle, category, C.byref(info), C.sizeof(info)):
        raise C.WinError(C.get_last_error())
    return info


def metadata(path, entry=None):
    with open_handle(path) as handle:
        info = handle_info(handle)
        attributes = info.attributes
        mode = stat.S_IFDIR if attributes & stat.FILE_ATTRIBUTE_DIRECTORY else stat.S_IFREG
        size = (info.size_high << 32) | info.size_low
        allocation = 0
        reason = None
        if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            tag = query_info(handle, FILE_ATTRIBUTE_TAG_INFO, AttributeTagInfo()).tag
            if tag & NAME_SURROGATE:
                mode = stat.S_IFLNK
                size = 0
            reason = "reparse_point"
        elif mode == stat.S_IFREG:
            if attributes & (stat.FILE_ATTRIBUTE_SPARSE_FILE | stat.FILE_ATTRIBUTE_COMPRESSED):
                allocation = query_info(handle, FILE_COMPRESSION_INFO, CompressionInfo()).compressed_size
            else:
                allocation = query_info(handle, FILE_STANDARD_INFO, StandardInfo()).allocation
        return Metadata(
            *info.identity, mode, size, info.links, unix_time(info.created),
            unix_time(info.modified), unix_time(info.accessed), attributes, allocation, reason,
        )


def allocated_size(info):
    return info.allocation


def allow_deep_folders():
    """Win32 directory handles have no comparable per-process limit."""


def lock_exclusive(file):
    """Lock an open file until it is closed. Raise OSError if another process holds it."""
    import msvcrt

    file.seek(0)
    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)


# Unlike on POSIX, a rename never replaces an existing file here.
publish_new = os.rename


def is_hidden(name, info):
    # Windows marks every drive root as hidden, but Explorer always shows drives.
    if name.endswith("\\"):
        return False
    return name.startswith(".") or bool(getattr(info, "st_flags", 0) & stat.FILE_ATTRIBUTE_HIDDEN)


@contextmanager
def open_directory(path, identity, parent_fd):
    with open_handle(path, list_directory=True) as handle:
        info = handle_info(handle)
        if info.identity != identity or info.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError(errno.ESTALE, os.strerror(errno.ESTALE))
        with os.scandir(native_path(path)) as entries:
            yield None, entries
