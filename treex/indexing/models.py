"""Scan settings and progress events."""

import os
from dataclasses import dataclass
from pathlib import Path

from treex import PROJECT_ROOT


DEFAULT_DB = PROJECT_ROOT / "data" / "index.sqlite"
COMPUTER_ROOT = "::computer::"
STATE_SUFFIX = ".review.sqlite"


@dataclass(frozen=True)
class ScanOptions:
    root: str | os.PathLike = Path.home()
    db: str | os.PathLike = DEFAULT_DB
    cross_devices: bool = False
    include_volumes: bool = False
    follow_bundles: bool = False
    exclude: tuple[str, ...] = ()
    snapshot_identity: tuple[int, int, float | None] | None = None


@dataclass(frozen=True)
class Progress:
    visited: int
    indexed: int
    errors: int
    access_errors: int
    current_dir: str
    phase: str = "scan"
