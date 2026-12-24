"""Public scanner interface and command-line entry point."""

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path

from treex.indexing.models import COMPUTER_ROOT, DEFAULT_DB, Progress, ScanOptions
from treex.indexing.paths import access_error, display_text, readonly_uri, sqlite_text
from treex.indexing.schema import APPLICATION_ID, SCHEMA, SCHEMA_VERSION
from treex.indexing.traversal import Scanner

from .full import build_index
from .retry import retry_index

__all__ = [
    "APPLICATION_ID", "COMPUTER_ROOT", "DEFAULT_DB", "SCHEMA", "SCHEMA_VERSION",
    "Progress", "ScanOptions", "Scanner", "access_error", "build_index", "display_text",
    "main", "readonly_uri", "retry_index", "sqlite_text",
]


def main():
    parser = argparse.ArgumentParser(description="Treex local filesystem indexer.")
    parser.add_argument("--root", default=Path.home(), help="scan root (default: home folder)")
    parser.add_argument("--db", default=DEFAULT_DB, help="path to the output SQLite database")
    parser.add_argument("--cross-devices", action="store_true", help="allow crossing into other devices")
    parser.add_argument("--include-volumes", action="store_true", help="include /Volumes when scanning /")
    parser.add_argument("--follow-bundles", action="store_true", help="index the contents of macOS packages")
    parser.add_argument("--exclude", action="append", default=[], help="exclude a path, absolute or relative to the root")
    parser.add_argument("--progress", action="store_true", help="write progress to stderr as JSON lines")
    args = parser.parse_args()
    options = ScanOptions(
        root=args.root, db=args.db, cross_devices=args.cross_devices,
        include_volumes=args.include_volumes, follow_bundles=args.follow_bundles,
        exclude=tuple(args.exclude),
    )

    def emit_progress(event):
        print(json.dumps(asdict(event)), file=sys.stderr, flush=True)

    try:
        result = build_index(options, progress=emit_progress if args.progress else None)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Treex: {error}", file=sys.stderr)
        return 1

    print(
        "Treex: {node_count:,} nodes, {file_count:,} files, {size_total:,} bytes, "
        "{error_count:,} errors ({access_error_count:,} access denied), "
        "{duration_seconds:.2f} s.".format(**result)
    )
    if result["access_error_count"] and sys.platform == "darwin":
        print(
            "To give the terminal access, open System Settings → "
            "Privacy & Security → Full Disk Access."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
