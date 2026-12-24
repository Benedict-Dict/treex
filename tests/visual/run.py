"""Serve a deterministic, synthetic index to the Playwright screenshot suite."""

import argparse
import json
import os
import sqlite3
import subprocess
import tempfile
import sys
from contextlib import closing
from pathlib import Path

from treex.indexing.schema import SCHEMA_VERSION, create_indexes, create_tables
from treex.storage.scan_history import DIFF_TABLE


ROOT = "/Volumes/Studio"
TIME = 1768478400
MIB = 1024 ** 2
# Folder, current MiB, previous MiB, example file.
FOLDERS = [
    ("Projects", 18432, 14336, "Studio archive.zip"),
    ("Media", 12288, 15360, "Studio reel.mov"),
    ("Documents", 3072, 2048, "Studio notes.pdf"),
    ("Design", 2450, 2450, "Brand guidelines.pdf"),
    ("Music", 1700, 1700, "Piano.wav"),
    ("Exports", 960, 960, "Preview.mp4"),
    ("Templates", 320, 320, "Letterhead.png"),
    ("Notes", 24, 24, "Ideas.md"),
]


def seed(db):
    create_tables(db)
    db.execute(DIFF_TABLE)

    def node(parent, name, path, kind, size, count):
        return db.execute("""
            INSERT INTO nodes (parent_id, name, name_fold, path, type, size_own, size_total,
                               apparent_total, file_count, created, modified, accessed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (parent, name, name.casefold(), path, kind, size if kind == "file" else 0,
              size, size, count, TIME - 86400, TIME - 3600, TIME)).lastrowid

    size = sum(current for _, current, _, _ in FOLDERS) * MIB
    root = node(None, "Studio", ROOT, "dir", size, len(FOLDERS))
    changes = 0
    for name, current, previous, filename in FOLDERS:
        path = f"{ROOT}/{name}"
        folder = node(root, name, path, "dir", current * MIB, 1)
        node(folder, filename, f"{path}/{filename}", "file", current * MIB, 1)
        if current != previous:
            changes += 1
            for target, kind in ((path, "dir"), (f"{path}/{filename}", "file")):
                db.execute("""
                    INSERT INTO scan_changes (path, type, old_type, status, allocated_before,
                                              allocated_after, logical_before, logical_after)
                    VALUES (?, ?, ?, 'modified', ?, ?, ?, ?)
                """, (target, kind, kind, previous * MIB, current * MIB, previous * MIB, current * MIB))
    meta = {
        "root": ROOT, "root_id": root, "platform": "darwin", "schema_version": SCHEMA_VERSION,
        "scanned_at": TIME, "full_scanned_at": TIME, "size_total": size, "error_count": 0,
        "node_count": 1 + 2 * len(FOLDERS), "file_count": len(FOLDERS),
        "space_sample": {"at": TIME, "volumes": [{"path": ROOT, "used": 384 * 1024**3, "free": 128 * 1024**3, "total": 512 * 1024**3}]},
        "history": {"status": "ready", "before": TIME - 86400, "after": TIME,
                    "counts": {"modified": changes}, "coverage": 0},
    }
    db.executemany("INSERT INTO meta VALUES (?, ?)", ((k, json.dumps(v)) for k, v in meta.items()))
    create_indexes(db)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update", action="store_true")
    args = parser.parse_args()
    package = subprocess.check_output(["node", "-p", "require.resolve('playwright/package.json')"], text=True)
    cli = Path(package.strip()).with_name("cli.js")
    command = ["node", str(cli), "test", "--config", "tests/visual/playwright.config.cjs"]
    if args.update:
        command.append("--update-snapshots=all")

    with tempfile.TemporaryDirectory(prefix="treex-visual-") as directory:
        path = Path(directory) / "index.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            seed(db)
        env = {**os.environ, "TREEX_INDEX": str(path), "TREEX_PYTHON": sys.executable}
        return subprocess.run(command, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
