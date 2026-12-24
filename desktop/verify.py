"""Check finished desktop releases against this checkout without running the application."""

import argparse
import io
import os
import plistlib
import stat
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from desktop.distribution import BACKEND_SOURCES, ENTRY_POINTS, LEGAL, add_legal, stage

APP = "Treex/Treex.app/"
DATA = "Treex/Treex Data/"
LINUX_MACHINES = {"x64": 62, "arm64": 183}
WINDOWS_EXE = "Treex/Treex.exe"
LEGAL_FILES = {"Treex/" + name for name in LEGAL}


def check_zip(archive):
    names = set()
    for entry in archive.infolist():
        name = entry.filename
        mode = entry.external_attr >> 16
        if entry.is_dir() and (entry.file_size or stat.S_ISLNK(mode)):
            raise ValueError(f"Invalid ZIP directory: {name}")
        if name in names or "\\" in name or ":" in name or any(
            part in ("", ".", "..") for part in name.removesuffix("/").split("/")
        ):
            raise ValueError(f"Duplicate or invalid ZIP path: {name}")
        names.add(name)
    corrupt = archive.testzip()
    if corrupt:
        raise ValueError(f"Failed CRC check: {corrupt}")
    return names


def require_files(archive, paths):
    names = set(archive.namelist())
    for name in paths:
        if name not in names or not archive.getinfo(name).file_size:
            raise ValueError(f"Missing or empty file: {name}")


def compare_files(archive, root, prefix="", *, exact=False):
    expected = set()
    actual = {name for name in archive.namelist() if name.startswith(prefix) and not name.endswith("/")}
    for path in sorted(root.rglob("*")):
        name = prefix + path.relative_to(root).as_posix()
        if path.is_symlink():
            content = os.fsencode(os.readlink(path))
        elif path.is_file():
            content = path.read_bytes()
        else:
            continue
        expected.add(name)
        if name not in actual:
            raise ValueError(f"Missing file: {name}")
        mode = archive.getinfo(name).external_attr >> 16
        if stat.S_ISLNK(mode) != path.is_symlink() or archive.read(name) != content:
            raise ValueError(f"File differs from expected content: {name}")
    if exact and actual - expected:
        raise ValueError(f"Unexpected file: {min(actual - expected)}")


def check_backend(archive, internal, expected):
    require_files(archive, [internal + BACKEND_SOURCES])
    if archive.read(internal + BACKEND_SOURCES) != (expected / BACKEND_SOURCES).read_bytes():
        raise ValueError("The backend was built from other sources than this checkout")


def check_pe(exe, *, gui=False):
    if len(exe) < 64 or not exe.startswith(b"MZ"):
        raise ValueError("Invalid Windows executable")
    pe = struct.unpack_from("<I", exe, 60)[0]
    if (pe + 94 > len(exe) or exe[pe:pe + 6] != b"PE\0\0\x64\x86"
            or exe[pe + 24:pe + 26] != b"\x0b\x02"):
        raise ValueError("Expected a Windows x64 binary")
    if gui and struct.unpack_from("<H", exe, pe + 24 + 68)[0] != 2:
        raise ValueError("Expected a Windows x64 GUI executable")


def windows_payload(exe):
    check_pe(exe, gui=True)
    # Go embeds the ZIP inside the PE image. Signatures can also occur in program data.
    end = len(exe)
    while (end := exe.rfind(b"PK\x05\x06", 0, end)) >= 0:
        if end + 22 > len(exe):
            continue
        size, offset, comment = struct.unpack_from("<IIH", exe, end + 12)
        start = end - size - offset
        if (start >= 0 and end + 22 + comment <= len(exe)
                and exe.startswith(b"PK\x03\x04", start) and exe.startswith(b"PK\x01\x02", end - size)):
            return io.BytesIO(exe[start:end + 22 + comment])
    raise ValueError("Missing embedded Windows runtime ZIP")


def verify_windows(archive, expected, runtime):
    require_files(archive, [WINDOWS_EXE])
    with ZipFile(windows_payload(archive.read(WINDOWS_EXE))) as payload:
        names = check_zip(payload)
        require_files(payload, ["python.exe", "python3.dll", "sqlite3.dll", "_sqlite3.pyd", "backend.py"])
        libraries = [name for name in names if name.startswith("python3") and name.endswith(".zip")]
        if len(libraries) != 1:
            raise ValueError("Expected one embedded Python standard library")
        library = libraries[0]
        stem = library.removesuffix(".zip")
        require_files(payload, [stem + ".dll", stem + "._pth"])
        check_pe(payload.read("python.exe"))
        check_pe(payload.read(stem + ".dll"))
        with ZipFile(io.BytesIO(payload.read(library))) as stdlib:
            check_zip(stdlib)
            require_files(stdlib, ["sqlite3/__init__.pyc", "json/__init__.pyc"])
        if payload.read("backend.py") != (expected / "backend.py").read_bytes():
            raise ValueError("Windows backend entry point differs from the checkout")
        for folder in ("web", "treex"):
            compare_files(payload, expected / folder, folder + "/", exact=True)
        if runtime:
            compare_files(payload, runtime, exact=True)


def verify_macos(archive, expected, app, arch):
    if not app.is_dir() or app.is_symlink():
        raise ValueError(f"Missing application bundle: {app}")
    contents = app / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    if info.get("CFBundleExecutable") != "Treex" or info.get("CFBundleIdentifier") != "app.treex.desktop":
        raise ValueError("Unexpected Treex bundle identity")
    for binary in ("MacOS/Treex", "Resources/backend/treex-backend"):
        name = APP + "Contents/" + binary
        require_files(archive, [name])
        if not (archive.getinfo(name).external_attr >> 16 & 0o111):
            raise ValueError(f"Missing execute permission: {name}")
        subprocess.run(["lipo", contents / binary, "-verify_arch", arch], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
    resources = APP + "Contents/Resources/"
    require_files(archive, [resources + "Treex.icns", resources + "backend/_internal/base_library.zip"])
    backend = [name for name in archive.namelist() if name.startswith(resources + "backend/_internal/")]
    if not any(Path(name).name.startswith("_sqlite3") and name.endswith(".so") for name in backend):
        raise ValueError("Missing SQLite extension in macOS backend")
    check_backend(archive, resources + "backend/_internal/", expected)
    compare_files(archive, expected / "web", resources + "web/", exact=True)
    compare_files(archive, app, APP, exact=True)


def verify_linux(archive, expected, path):
    arch = path.stem.removeprefix("Treex-Linux-")
    if arch not in LINUX_MACHINES:
        raise ValueError(f"Unknown Linux architecture in {path.name}")
    executable = "Treex/Treex"
    internal = "Treex/_internal/"
    names = archive.namelist()
    for entry in archive.infolist():
        if (entry.filename not in {"Treex/", DATA, executable, *LEGAL_FILES} and not entry.filename.startswith(internal)
                or stat.S_ISLNK(entry.external_attr >> 16)):
            raise ValueError(f"Unexpected Linux archive member: {entry.filename}")
    require_files(archive, [executable, internal + "base_library.zip"])
    if not (archive.getinfo(executable).external_attr >> 16 & 0o111):
        raise ValueError("Missing execute permission on Treex")
    libraries = [name for name in names if name.startswith(internal + "libpython") and ".so" in name]
    sqlite = [name for name in names if Path(name).name.startswith("_sqlite3") and name.endswith(".so")]
    if not libraries or not sqlite:
        raise ValueError("Missing Python or SQLite library in Linux runtime")
    for name in [executable, *libraries, *sqlite]:
        with archive.open(name) as binary:
            header = binary.read(20)
        if (len(header) != 20 or not header.startswith(b"\x7fELF\x02\x01")
                or struct.unpack_from("<H", header, 18)[0] != LINUX_MACHINES[arch]):
            raise ValueError(f"Expected a Linux {arch} ELF binary: {name}")
    require_files(archive, [internal + "linux_window.py"])
    if archive.read(internal + "linux_window.py") != (expected / "linux_window.py").read_bytes():
        raise ValueError("Linux GTK host differs from the checkout")
    check_backend(archive, internal, expected)
    compare_files(archive, expected / "web", internal + "web/", exact=True)


def verify(platform, path, *, app=None, runtime=None):
    with ZipFile(path) as archive, tempfile.TemporaryDirectory() as work:
        names = check_zip(archive)
        if DATA not in names or any(name.startswith(DATA) and name != DATA for name in names):
            raise ValueError("Expected an empty Treex Data directory")
        legal = Path(work).resolve() / "legal"
        legal.mkdir()
        add_legal(legal)
        compare_files(archive, legal, "Treex/")
        expected = Path(work).resolve() / "source"
        stage(platform, expected)
        if platform == "windows":
            if names != {"Treex/", DATA, WINDOWS_EXE, *LEGAL_FILES}:
                raise ValueError("Unexpected Windows archive layout")
            verify_windows(archive, expected, runtime)
        elif platform == "linux":
            verify_linux(archive, expected, path)
        else:
            allowed = {"Treex/", DATA, *LEGAL_FILES}
            if any(name not in allowed and not name.startswith((APP, "__MACOSX/")) for name in names):
                raise ValueError("Unexpected macOS archive layout")
            arch = path.stem.removeprefix("Treex-macOS-")
            if arch not in {"arm64", "x86_64"}:
                raise ValueError(f"Unknown macOS architecture in {path.name}")
            if app is None:
                sibling = path.parent / arch / "Treex.app"
                app = sibling if sibling.is_dir() else path.with_name("Treex.app")
            verify_macos(archive, expected, app, arch)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=ENTRY_POINTS)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--app", type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    path = args.archive
    if not path:
        if args.platform == "windows":
            path = Path("dist/Treex-Windows-x64.zip")
        else:
            label = "Linux" if args.platform == "linux" else "macOS"
            paths = list(Path("dist").glob(f"Treex-{label}-*.zip"))
            if len(paths) != 1:
                parser.error(f"Expected one {label} ZIP in dist. Specify --archive to select one.")
            path = paths[0]
    try:
        verify(args.platform, path, app=args.app, runtime=args.runtime)
    except (OSError, ValueError, BadZipFile, zlib.error, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Verification failed for {path}: {error}\n")
    print(f"Verified {path}")


if __name__ == "__main__":
    main()
