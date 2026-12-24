"""Stage desktop sources and viewer assets before platform-specific packaging."""

import argparse
import hashlib
import json
import shutil
from pathlib import Path

from treex import PROJECT_ROOT
from treex.api.assets import copy_web


# Shared Python packages ship by default. Keep host-only dependencies out of the other runtime.
ENTRY_POINTS = {
    "macos": "desktop/backend.py",
    "windows": "desktop/backend.py",
    "linux": "desktop/linux/linux_backend.py",
}
EXCLUSIONS = {
    "linux": ("applications/", "platforms/macos.py",
              "platforms/windows.py", "platforms/app_metadata_macos.py"),
    "macos": ("platforms/windows.py", "platforms/linux.py"),
    "windows": ("applications/", "platforms/macos.py", "platforms/linux.py",
                "platforms/app_metadata_macos.py"),
}

# Windows opens files without an extension only after asking which program to use.
LEGAL = {"LICENSE.txt": "LICENSE", "NOTICE.txt": "NOTICE"}


# PyInstaller stores the backend as bytecode of its own Python version. This list of source
# checksums travels in the archive and shows which sources it was built from.
BACKEND_SOURCES = "backend-sources.json"


def backend_sources(folder, entry):
    files = [folder / entry, *sorted((folder / "treex").rglob("*.py"))]
    checksums = {file.relative_to(folder).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest() for file in files}
    return json.dumps(checksums, indent=1).encode() + b"\n"


def add_legal(folder, project=PROJECT_ROOT):
    for name, source in LEGAL.items():
        shutil.copyfile(project / source, folder / name)


def copy_source(source, target):
    if not source.is_file() or source.resolve() != source:
        raise ValueError(f"Expected a regular Python source file: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def stage(platform, destination, project=PROJECT_ROOT):
    entry = project / ENTRY_POINTS[platform]
    copy_source(entry, destination / entry.name)
    package = project / "treex"
    for source in sorted(package.rglob("*.py")):
        relative = source.relative_to(package)
        if any(relative.is_relative_to(rule) for rule in EXCLUSIONS[platform]):
            continue
        copy_source(source, destination / "treex" / relative)
    if platform == "linux":
        copy_source(project / "desktop/linux/linux_window.py", destination / "linux_window.py")
    if platform != "windows":  # The Windows archive holds the sources themselves.
        (destination / BACKEND_SOURCES).write_bytes(backend_sources(destination, entry.name))
    copy_web(project / "web", destination / "web", platform)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=ENTRY_POINTS)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    stage(args.platform, args.destination)
