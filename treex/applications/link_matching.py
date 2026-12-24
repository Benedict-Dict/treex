"""Match product names and independent vendor hints against indexed paths."""

import os
import re
from pathlib import Path

from treex.indexing.paths import display_text

# Cyrillic names use the same CamelCase boundaries as Latin ones.
LOWER = r"a-z\u0430-\u044f\u0451"
UPPER = r"A-Z\u0410-\u042f\u0401"


def words(value):
    value = re.sub(rf"(?<=[{LOWER}0-9])(?=[{UPPER}])|(?<=[{UPPER}])(?=[{UPPER}][{LOWER}])", " ", value)
    return re.findall(r"[^\W_\d]+|\d+", value.casefold())


GENERIC = {"app", "application", "desktop", "code", "studio", "visual", "editor", "client", "helper",
           "software", "tools", "service", "adobe", "microsoft", "google", "apple"}


def name_matcher(names, vendor=None):
    """Match complete tokens, including CamelCase, acronym and number boundaries."""
    names = [name for name in names if 3 <= len(name) <= 128]
    if any(len(words(name)) > 1 for name in names):
        names = [name for name in names if name.casefold() not in GENERIC | {vendor}]
    parts = [words(name) for name in names]
    # Short names require punctuation, whitespace or an actual filename boundary.
    compact = {"".join(group) for group in parts if len("".join(group)) > 3}
    terms = {part for group in parts if len(group) > 1 for part in group
             if len(part) >= 5 and not part.isdigit() and part not in GENERIC and part != vendor}
    exact = [re.compile(r"(?<![^\W_])" + re.escape(name.casefold()) + r"(?![^\W_])") for name in names]
    longest = max(map(len, compact), default=0)

    def rank(name):
        folded = name.casefold()
        if any(pattern.search(folded) for pattern in exact):
            return 1
        if not compact:
            return 0
        tokens = words(name)
        for start in range(len(tokens)):
            joined = ""
            for end in range(start, len(tokens)):
                joined += tokens[end]
                if len(joined) > longest:
                    break
                if joined in compact:
                    return 2
        return 3 if terms.intersection(tokens) else 0

    hints = terms | {max(group, key=len) for group in parts if group}
    return rank, hints | {name.casefold() for name in names if not words(name)}


def developer_key(identifier):
    # Reverse DNS is a naming hint, not proof of authorship.
    parts = identifier.casefold().split(".")
    return parts[1] if len(parts) >= 3 and len(parts[1]) >= 3 else None


def vendor_evidence(identifier, names):
    """Do not count the same name twice, even if it is also a reverse DNS segment."""
    vendor = developer_key(identifier)
    if not vendor:
        return None, lambda _: 0
    normalized = "".join(words(vendor))
    distinct = [name for name in names if "".join(words(name)) != normalized]
    if not distinct:
        return None, lambda _: 0
    rank, _ = name_matcher(distinct, vendor)
    return vendor, rank


def index_matches(index, names, generation, vendor):
    rank, hints = name_matcher(names, vendor)
    if not hints:
        return
    with index.connect(generation) as db:
        column = "name_fold"
        if db.execute("PRAGMA user_version").fetchone()[0] == 1:
            db.create_function("fold", 1, lambda name: display_text(name).casefold())
            column = "fold(name)"
        # Keep original capitalization for word boundaries. Read the size in this
        # pass so a broad match doesn't cause one additional lookup per path.
        condition = " OR ".join(f"instr({column}, ?) > 0" for _ in hints)
        rows = db.execute(f"""
            SELECT id, path, name, type, CASE WHEN error IS NULL AND skip_reason IS NULL THEN size_total END
            FROM nodes WHERE {condition}
        """, tuple(sorted(hints)))
        for node_id, path, name, kind, size in rows:
            priority = rank(display_text(name))
            if priority:
                reason = ("name", "normalized", "word")[priority - 1]
                yield Path(os.fsdecode(path)), reason, kind, size, node_id in db.partial_folders
