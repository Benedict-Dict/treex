"""Build a complete index and compare it with the previous generation."""

import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from treex.indexing.models import COMPUTER_ROOT, ScanOptions
from treex.indexing.paths import display_text, readonly_uri, sqlite_text
from treex.indexing.schema import SCHEMA_VERSION, create_indexes, create_tables
from treex.indexing.traversal import Scanner
from treex.platforms import filesystem
from treex.storage.review_store import sample_space, space_locations
from treex.storage.scan_history import build_comparison

from .publication import check_destination, index_workfile, publish_index


def build_index(options=ScanOptions(), *, progress=None, publish_lock=None, cancelled=None, begin_publish=None):
    """Return scan metadata after publishing a complete index atomically."""
    started = time.time()
    start_clock = time.monotonic()
    computer = os.fspath(options.root) == COMPUTER_ROOT
    root = COMPUTER_ROOT if computer else os.path.abspath(os.path.expanduser(options.root))
    if not computer and any(os.path.normcase(os.path.abspath(os.path.join(root, path))) == os.path.normcase(root)
                            for path in options.exclude):
        raise ValueError("The scan root is listed in the exclusions.")
    root_stat = None if computer else filesystem.metadata(root)
    db_path = Path(options.db).expanduser()
    destination = db_path.parent.resolve() / db_path.name
    if os.path.normcase(root) == os.path.normcase(str(destination)):
        raise ValueError("The index path matches the scan root.")
    generation = check_destination(destination, root_stat)
    with index_workfile(destination) as temporary:
        with closing(sqlite3.connect(temporary, uri=True)) as db, db:
            if cancelled is not None:
                db.set_progress_handler(cancelled, 1000)
            create_tables(db)
            scanner = Scanner(db, root, destination, options, root_stat.st_dev if root_stat else None, progress)
            if computer:
                scanner.scan_volumes(filesystem.local_roots())
            else:
                scanner.scan(root_stat)
            create_indexes(db)
            root_id, size_total, file_count, apparent_total = db.execute(
                "SELECT id, size_total, file_count, apparent_total FROM nodes WHERE parent_id IS NULL"
            ).fetchone()
            volume_paths = ([os.fsdecode(row[0]) for row in db.execute(
                "SELECT path FROM nodes WHERE parent_id = ? ORDER BY name", (root_id,)
            )] if computer else [root])
            sample = sample_space(space_locations((display_text(sqlite_text(p)), p) for p in volume_paths), filesystem)
            scanned_at = time.time()
            result = {
                "schema_version": SCHEMA_VERSION,
                "space_sample": sample,
                "root": root,
                "root_id": root_id,
                "started_at": started,
                "scanned_at": scanned_at,
                "full_scanned_at": scanned_at,
                "duration_seconds": time.monotonic() - start_clock,
                "platform": sys.platform,
                "node_count": scanner.indexed,
                "visited_count": scanner.visited,
                "error_count": scanner.errors,
                "access_error_count": scanner.access_errors,
                "size_total": size_total,
                "apparent_total": apparent_total,
                "file_count": file_count,
                "cross_devices": options.cross_devices,
                "include_volumes": options.include_volumes,
                "follow_bundles": options.follow_bundles,
                "exclude": list(options.exclude),
                "scan_mounts": [[path, identity] for path, identity in scanner.mounts.items()],
            }
            uri = readonly_uri(destination) if generation is not None else None
            history, previous_generation = build_comparison(
                db, result, uri, lambda: scanner.report(force=True, phase="comparison"),
                output_path=scanner.output_path,
            )
            if previous_generation != generation:
                raise ValueError("The index changed during the scan.")
            result.update(history=history, duration_seconds=time.monotonic() - start_clock)
            db.executemany("INSERT INTO meta VALUES (?, ?)", (
                (key, json.dumps(value)) for key, value in result.items()
            ))
        publish_index(temporary, destination, root_stat, publish_lock, cancelled, generation=previous_generation,
                      begin_publish=begin_publish)
    return result
