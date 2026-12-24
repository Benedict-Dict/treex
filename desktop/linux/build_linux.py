"""Build the portable Linux archive natively or in a pinned Debian 12 container."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from desktop.distribution import BACKEND_SOURCES, ENTRY_POINTS, LEGAL, add_legal, stage
from desktop.toolchain import (
    BUILD, DIST, PROJECT_ROOT, base_python, current_arch, environment, make_zip, require, save_archive,
)
from desktop.verify import verify

FOLDER = BUILD / "linux"
# Debian 12 and its Python image keep the archives usable with glibc 2.35 and later.
IMAGE = "python:3.11-bookworm@sha256:59ce5371bb6eb927616f5882ac7a38a9230df547ef128c25f2e52327c2639fc6"


def build():
    require("objdump", "On Debian and Ubuntu install binutils.")
    arch = current_arch()
    python = environment(base_python(), FOLDER / f"venv-{arch}")
    with tempfile.TemporaryDirectory(prefix="work-", dir=FOLDER) as temporary:
        work = Path(temporary)
        source = work / "source"
        stage("linux", source)
        result = subprocess.run([
            python, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--onedir", "--name", "Treex",
            "--distpath", work / "staging", "--workpath", work / "build", "--specpath", work,
            "--add-data", f"{source / 'web'}:web", "--add-data", f"{source / 'linux_window.py'}:.",
            "--add-data", f"{source / BACKEND_SOURCES}:.",
            Path(ENTRY_POINTS["linux"]).name,
        ], cwd=source, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache")})
        if result.returncode:
            raise SystemExit("PyInstaller failed. If the Python library is missing, install python3-dev "
                             "on Debian and Ubuntu.")
        (work / "staging/Treex/Treex Data").mkdir()
        add_legal(work / "staging/Treex")
        archive = work / f"Treex-Linux-{arch}.zip"
        make_zip(work / "staging", archive)
        verify("linux", archive)
        save_archive(archive, DIST)
    print(f"Verified dist/{archive.name}", flush=True)


def build_in_container(arch):
    # Docker mounts and user mapping below rely on POSIX paths.
    if sys.platform == "win32":
        raise SystemExit("Build Linux archives on Linux, on a Mac or inside WSL.")
    require("docker", "Install Docker to build Linux archives on another system or architecture.")
    FOLDER.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="output-", dir=FOLDER) as output:
        # Sources are read-only, and dist with the local index never enters the container.
        mounts = [f"{PROJECT_ROOT / name}:/work/{name}:ro" for name in
                  ("desktop", "scripts", "treex", "web", *LEGAL.values())]
        mounts += [f"{FOLDER}:/work/build/linux", f"{output}:/work/dist"]
        subprocess.run([
            "docker", "run", "--rm", "--platform", {"arm64": "linux/arm64", "x64": "linux/amd64"}[arch],
            "--user", f"{os.getuid()}:{os.getgid()}", "--env", "HOME=/tmp", "--env", "PYTHONDONTWRITEBYTECODE=1",
            *(part for mount in mounts for part in ("--volume", mount)),
            "--workdir", "/work", IMAGE, "python", "scripts/dev.py", "build", "linux",
        ], check=True)
        name = f"Treex-Linux-{arch}.zip"
        save_archive(Path(output) / name, DIST)
