"""Query an index for matches, rankings, errors and generated folders."""

import unicodedata

from treex.indexing.paths import display_text

from .index_connection import APIError
from .index_metadata import node_json


def discovery(db, kind, value, limit, offset, filters=None):
    orders = {"size": "size_total DESC, id", "age": "modified, id"}
    args = []
    scope = ""
    if kind == "search":
        if db.execute("PRAGMA user_version").fetchone()[0] == 1:
            db.create_function("treex_casefold", 1, lambda name: display_text(name).casefold())
            name = "treex_casefold(name)"
        else:
            name = "name_fold"
        filters = filters or {}
        conditions = []
        if value:
            # File systems keep names composed or decomposed. The index stores them unchanged.
            forms = sorted({unicodedata.normalize(form, value.casefold()) for form in ("NFC", "NFD")})
            conditions.append("(" + " OR ".join(f"instr({name}, ?) > 0" for _ in forms) + ")")
            args.extend(forms)
        for key, expression in (
            ("type", "type = ?"), ("min_size", "size_total >= ? AND error IS NULL AND skip_reason IS NULL"),
            ("modified_after", "modified >= ?"), ("modified_before", "modified < ?"),
        ):
            if key in filters:
                conditions.append(expression)
                args.append(filters[key])
        if "folder" in filters:
            root = db.execute("""
                SELECT id FROM nodes WHERE id = ? AND (
                    type = 'dir' OR (type = 'bundle' AND EXISTS (
                        SELECT 1 FROM nodes AS child WHERE child.parent_id = nodes.id
                    ))
                )
            """, (filters["folder"],)).fetchone()
            if root is None:
                raise APIError(404, "node_missing", "The search folder is missing from the current index.")
            # Only containers can have children. Materialize their IDs, not
            # every file ID, and still match files in expanded bundles.
            scope = """WITH RECURSIVE containers(id) AS (
                SELECT ?
                UNION ALL SELECT n.id FROM nodes n JOIN containers d ON n.parent_id = d.id
                WHERE n.id > d.id AND (n.type = 'dir' OR n.type = 'bundle')
            ) """
            args.insert(0, root["id"])
            conditions.append("parent_id IN (SELECT id FROM containers) AND id > parent_id")
        condition = " AND ".join(conditions) or "1"
        order = orders.get(filters.get("sort"), "id")
    elif kind == "errors":
        condition = "error IS NOT NULL"
        order = "id"
    else:
        condition = "type IN ('file', 'bundle')"
        if value == "age":
            condition += " AND modified IS NOT NULL"
        order = orders[value]
    rows = db.execute(
        scope + "SELECT id, parent_id, name, path, type, size_total, modified, error, skip_reason FROM nodes "
        f"WHERE {condition} ORDER BY {order} LIMIT ? OFFSET ?",
        (*args, limit + 1, offset),
    ).fetchall()
    return {
        "items": [db.annotate(node_json(row)) for row in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def generated(db, kind, sort, limit, offset):
    name = "lower(name)" if db.execute("PRAGMA user_version").fetchone()[0] == 1 else "name_fold"
    ordering = "file_count DESC, size_total DESC, id" if sort == "files" else "size_total DESC, file_count DESC, id"
    rows = db.execute(f"""
        WITH candidates AS (
            SELECT id, parent_id, name, path, type, size_total, file_count, error, skip_reason, {name} AS folded
            FROM nodes WHERE type = 'dir' AND skip_reason IS NULL AND (file_count > 0 OR error IS NOT NULL)
            AND {name} IN ('node_modules', '.venv', 'venv', 'env', 'build', 'dist', 'out', 'target',
                           '.next', '.nuxt', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache')
        ), classified AS (
            SELECT n.*, CASE
                WHEN folded = 'node_modules' THEN 'dependencies'
                WHEN folded IN ('.venv', 'venv', 'env') AND EXISTS (
                    SELECT 1 FROM nodes WHERE parent_id = n.id AND type = 'file' AND name = 'pyvenv.cfg'
                ) THEN 'environment'
                WHEN folded = 'target' AND EXISTS (
                    SELECT 1 FROM nodes WHERE parent_id = n.parent_id AND type = 'file' AND name = 'Cargo.toml'
                ) THEN 'build'
                WHEN folded IN ('build', 'dist', 'out') AND EXISTS (
                    SELECT 1 FROM nodes WHERE parent_id = n.parent_id AND type = 'file'
                    AND name IN ('package.json', 'pyproject.toml', 'CMakeLists.txt', 'Cargo.toml')
                ) THEN 'build'
                WHEN folded IN ('.next', '.nuxt') THEN 'build'
                WHEN folded IN ('__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache') THEN 'cache'
            END AS category FROM candidates n
        )
        SELECT id, parent_id, name, path, type, size_total, file_count, error, category,
               CASE WHEN category = 'environment' THEN 'pyvenv.cfg'
                    WHEN folded = 'target' THEN 'Cargo.toml'
                    WHEN folded IN ('build', 'dist', 'out') THEN (
                        SELECT MIN(name) FROM nodes WHERE parent_id = classified.parent_id AND type = 'file'
                        AND name IN ('package.json', 'pyproject.toml', 'CMakeLists.txt', 'Cargo.toml')
                    ) END AS marker
        FROM classified WHERE category IS NOT NULL AND (? = 'all' OR category = ?)
        ORDER BY {ordering} LIMIT ? OFFSET ?
    """, (kind, kind, limit + 1, offset)).fetchall()
    return {"items": [db.annotate(node_json(row)) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}
