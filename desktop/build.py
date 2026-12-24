"""Build Treex archives into dist/. Tools and caches stay in build/."""

import argparse
import subprocess
import sys
from zipfile import BadZipFile

from desktop.toolchain import DIST, current_arch, write_checksums

RELEASES = (("macos", "arm64"), ("macos", "x64"), ("windows", "x64"), ("linux", "arm64"), ("linux", "x64"))


def build(system, arch, release):
    DIST.mkdir(exist_ok=True)
    if system == "macos":
        from desktop.macos.build_macos import build as run
        run(arch, release)
    elif system == "windows":
        from desktop.windows.build_windows import build as run
        run()
    else:
        from desktop.linux import build_linux
        if release or sys.platform != "linux" or arch != current_arch():
            build_linux.build_in_container(arch)
        else:
            build_linux.build()


def main():
    parser = argparse.ArgumentParser(prog="dev.py build", description=__doc__)
    parser.add_argument("target", choices=("macos", "windows", "linux", "all"),
                        help="all builds the five release archives on a Mac")
    parser.add_argument("--arch", choices=("arm64", "x64"), help="defaults to this computer, Windows is always x64")
    parser.add_argument("--release", action="store_true",
                        help="use the pinned Python (macOS) or container (Linux) for older system versions")
    args = parser.parse_args()
    if args.target in ("macos", "all") and sys.platform != "darwin":
        parser.error("macOS builds require a Mac")
    if args.target == "all":
        if args.arch:
            parser.error("--arch does not apply to all")
        builds = [(system, arch, True) for system, arch in RELEASES]
    else:
        arch = args.arch or ("x64" if args.target == "windows" else current_arch())
        if args.target == "windows" and arch != "x64":
            parser.error("Windows builds support only x64")
        if args.target == "macos" and arch != current_arch() and not args.release:
            parser.error("another macOS architecture requires --release")
        builds = [(args.target, arch, args.release)]
    for system, arch, release in builds:
        print(f"Building {system} {arch}", flush=True)
        build(system, arch, release)
        # Keep the sums correct even if a later build stops.
        write_checksums(DIST)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"Build failed: {error}")
    except (OSError, ValueError, BadZipFile) as error:
        sys.exit(f"Build failed: {error}")
