"""Prepare pinned build tools inside build/ without touching the system."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from treex import PROJECT_ROOT

BUILD = PROJECT_ROOT / "build"
DIST = PROJECT_ROOT / "dist"
REQUIREMENTS = PROJECT_ROOT / "desktop/requirements-build.txt"


def require(command, hint):
    if shutil.which(command) is None:
        raise SystemExit(f"{command} was not found. {hint}")


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def download(url, checksum, path):
    """Keep one verified copy. A damaged or partial file is downloaded again."""
    if path.is_file() and sha256(path) == checksum:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {url}", flush=True)
    fd, name = tempfile.mkstemp(prefix=".download-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as file, urllib.request.urlopen(url, timeout=60) as response:
            shutil.copyfileobj(response, file)
        actual = sha256(temporary)
        if actual != checksum:
            raise ValueError(f"Checksum mismatch for {url}: expected {checksum}, got {actual}")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def environment(base, folder):
    """Return the Python of a virtual environment with the pinned PyInstaller."""
    version = subprocess.check_output([base, "-c", "import sys; print(sys.version, sys._base_executable)"], text=True)
    stamp = folder / ".treex-build"
    expected = f"{sha256(REQUIREMENTS)}\n{version}"
    python = folder / "bin/python"
    if stamp.is_file() and stamp.read_text() == expected and python.exists():
        return python
    print(f"Preparing {folder.relative_to(PROJECT_ROOT)}", flush=True)
    try:
        subprocess.run([base, "-m", "venv", "--clear", folder], check=True)
    except subprocess.CalledProcessError as error:
        raise SystemExit("Could not create a virtual environment. "
                         "On Debian and Ubuntu install python3-venv.") from error
    subprocess.run([python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-cache-dir",
                    "--only-binary", ":all:", "--require-hashes", "-r", REQUIREMENTS], check=True)
    stamp.write_text(expected)
    return python


def make_zip(source, output, prefix=""):
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_symlink() and (not path.is_file() or not path.resolve().is_relative_to(source.resolve())):
                raise ValueError(f"Unexpected bundle link: {path}")
            archive.write(path, prefix + path.relative_to(source).as_posix())


def save_archive(archive, dist):
    """Replace a published archive only after the new one is fully written to the same disk."""
    temporary = dist / f".{archive.name}.new"
    try:
        # In a container the work and output folders are different mounts, so a rename alone fails.
        shutil.copyfile(archive, temporary)
        os.replace(temporary, dist / archive.name)
    finally:
        temporary.unlink(missing_ok=True)


def write_checksums(dist):
    for archive in dist.glob("Treex-*.zip"):
        line = f"{sha256(archive)}  {archive.name}\n"
        archive.with_suffix(".sha256.txt").write_bytes(line.encode())


def current_arch():
    machine = platform.machine().lower()
    arch = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(machine)
    if arch is None:
        raise SystemExit(f"Unsupported architecture: {machine}")
    return arch


def base_python():
    # A virtual environment must not become the base of another one.
    return Path(sys._base_executable)
