"""Build, sign and publish the macOS application."""

import os
import plistlib
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from desktop.distribution import BACKEND_SOURCES, add_legal, stage
from desktop.macos.publish_macos import publish
from desktop.toolchain import BUILD, DIST, PROJECT_ROOT, base_python, current_arch, download, environment, require
from desktop.verify import verify
from treex import __version__

FOLDER = BUILD / "macos"
MINIMUM = "12.0"
RELEASE_MINIMUM = "13.0"
MACHINES = {"arm64": "arm64", "x64": "x86_64"}
# System and Homebrew builds require the macOS version they were compiled on.
PYTHON_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
              "cpython-3.11.18+20261215-{}-apple-darwin-install_only_stripped.tar.gz")
PYTHONS = {
    "arm64": ("aarch64", "4532afc17efb9c01267f8ff8e691b5cbd7479e5dfa77c8987043c8d6124af2c8"),
    "x64": ("x86_64", "56b1ed9e7e9a6b70e827026058a0fdba5bbaab843df22d0da376a05a99feea15"),
}


def pinned_python(arch):
    name, checksum = PYTHONS[arch]
    folder = FOLDER / f"python-{arch}"
    stamp = folder / ".treex-build"
    if not stamp.is_file() or stamp.read_text() != checksum:
        archive = download(PYTHON_URL.format(name), checksum, FOLDER / f"python-{arch}.tar.gz")
        shutil.rmtree(folder, ignore_errors=True)
        with tempfile.TemporaryDirectory(dir=FOLDER) as temporary:
            with tarfile.open(archive) as source:
                source.extractall(temporary, filter="tar")
            os.replace(Path(temporary) / "python", folder)
        stamp.write_text(checksum)
        archive.unlink()
    return folder / "bin/python3"


def version(value):
    return tuple(map(int, value.split(".")))


def minimum_version(python, minimum):
    """Never promise an older macOS than the bundled Python supports."""
    base = subprocess.check_output([python, "-c", "import sys; print(sys._base_executable)"], text=True).strip()
    report = subprocess.check_output(["xcrun", "vtool", "-show-build", base], text=True)
    # Old load commands name the field "version", which newer ones use for the build tool.
    field = "version" if "LC_VERSION_MIN_MACOSX" in report else "minos"
    found = [words[1] for line in report.splitlines() if len(words := line.split()) == 2 and words[0] == field]
    return max([minimum, *found[:1]], key=version)


def build(arch, release=False):
    require("xcrun", "Install the Xcode Command Line Tools: xcode-select --install")
    if arch != current_arch():
        try:
            subprocess.run(["arch", f"-{MACHINES[arch]}", "/usr/bin/true"], check=True, capture_output=True)
        except subprocess.CalledProcessError as error:
            raise SystemExit("Building for Intel on Apple silicon requires Rosetta.") from error
    base = pinned_python(arch) if release else base_python()
    python = environment(base, FOLDER / (f"venv-{arch}" if release else "venv"))
    minimum = minimum_version(python, RELEASE_MINIMUM if release else MINIMUM)
    machine = MACHINES[arch]
    modules = FOLDER / "swift-cache"
    modules.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="work-", dir=FOLDER) as temporary:
        work = Path(temporary)
        source = work / "source"
        staging = work / "Treex"
        app = staging / "Treex.app"
        contents = app / "Contents"
        resources = contents / "Resources"
        for folder in (contents / "MacOS", resources, staging / "Treex Data"):
            folder.mkdir(parents=True)
        add_legal(staging)
        stage("macos", source)
        # Apple's /usr/bin shims fail in Intel processes when the tools ship only for Apple silicon.
        lipo = subprocess.check_output(["xcrun", "--find", "lipo"], text=True).strip()
        env = {**os.environ, "PATH": os.pathsep.join((str(Path(lipo).parent), os.environ["PATH"])),
               "PYINSTALLER_CONFIG_DIR": str(work / "cache")}
        os.replace(source / "web", resources / "web")
        subprocess.run([
            python, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--onedir", "--name", "treex-backend",
            "--workpath", work / "pyinstaller", "--specpath", work, "--distpath", work / "runtime",
            "--add-data", f"{source / BACKEND_SOURCES}:.", "backend.py",
        ], cwd=source, env=env, check=True)
        subprocess.run(["ditto", work / "runtime/treex-backend", resources / "backend"], check=True)

        info = plistlib.loads((PROJECT_ROOT / "desktop/macos/Info.plist").read_bytes())
        info["LSMinimumSystemVersion"] = minimum
        info["CFBundleShortVersionString"] = info["CFBundleVersion"] = __version__
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run([
            "xcrun", "swiftc", "-O", "-parse-as-library", "-module-cache-path", modules,
            "-target", f"{machine}-apple-macosx{minimum}",
            *sorted((PROJECT_ROOT / "desktop/macos").glob("*.swift")), "-o", contents / "MacOS/Treex",
        ], check=True)
        subprocess.run(["xcrun", "swift", "-module-cache-path", modules, PROJECT_ROOT / "desktop/make-icon.swift",
                        PROJECT_ROOT / "desktop/app-icon.svg", resources / "Treex.icns"], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", app], check=True)

        archive = work / f"Treex-macOS-{machine}.zip"
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", staging, archive], check=True)
        verify("macos", archive, app=app)
        # Only the version for this Mac belongs at dist/Treex.app, next to the local data folder.
        output = DIST if arch == current_arch() else DIST / machine
        publish(app, archive, output, DIST)
    print(f"Verified {(output / 'Treex.app').relative_to(PROJECT_ROOT)} and dist/{archive.name} "
          f"(macOS {minimum} or later, {machine})")
