"""Inspect launchd jobs from local property lists."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from treex.platforms.app_metadata_macos import read_plist

LABEL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}")


@dataclass(frozen=True)
class LaunchJob:
    path: Path
    label: str
    program: Path | None
    scope: str
    embedded: bool
    linked: bool
    run_at_load: bool = False


def read_job(path, app, scope, *, embedded=False, helpers=()):
    if path.suffix.casefold() != ".plist":
        return None
    data = read_plist(path)
    if not data or not isinstance(label := data.get("Label"), str) or not LABEL.fullmatch(label):
        return None
    arguments = data.get("ProgramArguments")
    executable = data.get("Program") or (arguments[0] if isinstance(arguments, list) and arguments else None)
    relative = data.get("BundleProgram")
    if embedded and isinstance(relative, str) and relative and not Path(relative).is_absolute():
        executable = os.fspath(app / relative)
    program = None
    if isinstance(executable, str) and executable.startswith("/") and "\x00" not in executable:
        try:
            program = Path(executable).resolve()
        except (OSError, RuntimeError):
            pass
    helper = program is not None and program in helpers and label.casefold() == program.name.casefold()
    linked = program is not None and (program.is_relative_to(app) or helper)
    return LaunchJob(path, label, program, scope, embedded, linked, data.get("RunAtLoad") is True)
