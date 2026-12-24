"""Build the portable Windows x64 archive on any system with Go."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

from desktop.distribution import add_legal, stage
from desktop.toolchain import BUILD, DIST, PROJECT_ROOT, download, make_zip, require, save_archive
from desktop.verify import verify
from treex import __version__

FOLDER = BUILD / "windows"
SOURCES = PROJECT_ROOT / "desktop/windows"
PYTHON_URL = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
WINRES = "github.com/tc-hib/go-winres@v0.3.3"


def go_environment():
    # A writable module cache lets the whole build folder be deleted normally.
    return {**os.environ, "GOCACHE": str(FOLDER / "gocache"), "GOMODCACHE": str(FOLDER / "mod"),
            "GOFLAGS": "-modcacherw"}


def build():
    require("go", "Install Go 1.26 or later: https://go.dev/dl/")
    FOLDER.mkdir(parents=True, exist_ok=True)
    python = download(PYTHON_URL, PYTHON_SHA256, FOLDER / PYTHON_URL.rsplit("/", 1)[1])
    env = go_environment()
    subprocess.run(["go", "test", SOURCES / "launcher.go", SOURCES / "launcher_test.go"], env=env, check=True)

    with tempfile.TemporaryDirectory(prefix="work-", dir=FOLDER) as temporary:
        work = Path(temporary)
        runtime = work / "runtime"
        launcher = work / "launcher"
        staging = work / "staging"
        launcher.mkdir()
        (staging / "Treex/Treex Data").mkdir(parents=True)
        add_legal(staging / "Treex")
        with ZipFile(python) as archive:
            archive.extractall(runtime)
        stage("windows", runtime)
        make_zip(runtime, launcher / "payload.zip")
        for name in ("launcher.go", "launcher_windows.go", "window_windows.go", "go.mod", "go.sum"):
            shutil.copyfile(SOURCES / name, launcher / name)
        # The version suffix keeps the tool out of the launcher's own dependencies.
        subprocess.run(["go", "run", WINRES, "simply", "--arch", "amd64",
                        "--icon", PROJECT_ROOT / "web/assets/app-icon.png", "--manifest", "gui",
                        "--file-version", __version__, "--product-version", __version__,
                        "--product-name", "Treex", "--file-description", "Treex",
                        "--original-filename", "Treex.exe"], cwd=launcher, env=env, check=True)
        subprocess.run(["go", "build", "-trimpath", "-ldflags=-H=windowsgui -s -w",
                        "-o", staging / "Treex/Treex.exe", "."], cwd=launcher, check=True,
                       env={**env, "GOOS": "windows", "GOARCH": "amd64", "CGO_ENABLED": "0"})
        archive = work / "Treex-Windows-x64.zip"
        make_zip(staging, archive)
        verify("windows", archive, runtime=runtime)
        save_archive(archive, DIST)
    print(f"Verified dist/{archive.name}")
