"""Index tables, node inserts and post-scan query indexes."""

import sys


SCHEMA_VERSION = 5
APPLICATION_ID = 0x54524558  # TREX
SCHEMA = """
CREATE TABLE nodes (
    id INTEGER PRIMARY KEY,
    parent_id INTEGER REFERENCES nodes(id),
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('dir', 'file', 'symlink', 'bundle', 'other')),
    size_own INTEGER NOT NULL DEFAULT 0,
    size_total INTEGER NOT NULL DEFAULT 0,
    apparent_size INTEGER,
    apparent_total INTEGER,
    name_fold TEXT,
    file_count INTEGER NOT NULL DEFAULT 0,
    created REAL,
    modified REAL,
    accessed REAL,
    uid INTEGER,
    gid INTEGER,
    mode INTEGER,
    is_hidden INTEGER NOT NULL DEFAULT 0,
    flags INTEGER,
    error TEXT,
    skip_reason TEXT,
    error_count INTEGER NOT NULL DEFAULT 0,
    access_error_count INTEGER NOT NULL DEFAULT 0,
    hidden_visits INTEGER NOT NULL DEFAULT 0,
    move_key TEXT
);
CREATE TABLE entry_identities (
    node_id INTEGER NOT NULL REFERENCES nodes(id),
    kind TEXT NOT NULL,
    device TEXT NOT NULL,
    inode TEXT NOT NULL,
    size INTEGER NOT NULL,
    PRIMARY KEY (node_id, kind, device, inode)
) WITHOUT ROWID;
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

HIDDEN_LINKS = """
CREATE TABLE IF NOT EXISTS hidden_links (
    node_id INTEGER NOT NULL, device TEXT NOT NULL, inode TEXT NOT NULL,
    logical INTEGER NOT NULL, names INTEGER NOT NULL,
    PRIMARY KEY (node_id, device, inode)
) WITHOUT ROWID
"""

INSERT_NODE_TEMPLATE = """
INSERT INTO nodes (
    parent_id, name, path, type, size_own, size_total, apparent_size, file_count,
    created, modified, accessed, uid, gid, mode, is_hidden, flags, apparent_total, name_fold{column}
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?{value})
"""
INSERT_NODE = INSERT_NODE_TEMPLATE.format(column="", value="")
INSERT_NODE_WITH_IDENTITY = INSERT_NODE_TEMPLATE.format(column=", move_key", value=", ?")


def create_tables(db):
    db.executescript(SCHEMA)
    db.execute(HIDDEN_LINKS)
    if sys.platform == "darwin":
        db.execute("""CREATE TABLE app_metadata (
                    node_id INTEGER PRIMARY KEY REFERENCES nodes(id), bundle_id TEXT NOT NULL,
                    display_name TEXT, version TEXT, plist_stamp TEXT
                )""")


def create_indexes(db):
    # Keep name lookup separate from the covering tree index. Folder
    # and project queries need only the much smaller set of directories.
    db.execute("CREATE INDEX nodes_parent_name ON nodes (parent_id, name)")
    db.execute("""CREATE INDEX nodes_tree ON nodes
                          (parent_id, (error IS NOT NULL) DESC, size_total DESC, id, is_hidden, type, error, skip_reason)""")
    db.execute("""CREATE INDEX nodes_folders ON nodes (parent_id, size_total DESC, id)
                          WHERE type = 'dir' OR type = 'bundle'""")
    db.execute("CREATE INDEX nodes_project_names ON nodes (name_fold) WHERE type = 'dir'")
    db.execute("CREATE INDEX nodes_largest ON nodes (size_total DESC, id) WHERE type IN ('file', 'bundle')")
    db.execute("CREATE INDEX nodes_oldest ON nodes (modified, id) WHERE type IN ('file', 'bundle') AND modified IS NOT NULL")
    db.execute("CREATE INDEX nodes_errors ON nodes (id) WHERE error IS NOT NULL")
    db.execute("""CREATE INDEX nodes_gaps ON nodes(parent_id)
                          WHERE error IS NOT NULL OR skip_reason IS NOT NULL""")
    db.execute("CREATE INDEX entry_identity ON entry_identities (kind, device, inode)")
    db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
