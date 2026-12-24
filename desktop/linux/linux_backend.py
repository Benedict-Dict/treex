"""Start GTK with system libraries, keeping the scanner in the bundled interpreter."""

import os
import sys
from pathlib import Path

from treex.cli.desktop_backend import main


if __name__ == "__main__":
    if sys.argv[1:2] == ["--backend"]:
        del sys.argv[1]
        raise SystemExit(main())

    # PyInstaller's library path must not override GTK or WebKit subprocess libraries.
    env = os.environ.copy()
    if "LD_LIBRARY_PATH_ORIG" in env:
        env["LD_LIBRARY_PATH"] = env.pop("LD_LIBRARY_PATH_ORIG")
    else:
        env.pop("LD_LIBRARY_PATH", None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    python = "/usr/bin/python3"
    window = Path(__file__).with_name("linux_window.py")
    try:
        os.execve(python, [python, "-I", str(window), sys.executable, *sys.argv[1:]], env)
    except OSError as error:
        sys.exit(f"Treex requires system Python 3 with PyGObject: {error}")
