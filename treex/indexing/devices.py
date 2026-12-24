"""Follow volumes that got another device number, for example after a restart."""

from treex.platforms import filesystem


def renumber(column, devices):
    """SQL for a move key, "device:inode:created", with its device replaced."""
    prefix = f"substr({column}, 1, instr({column}, ':') - 1)"
    cases = " ".join(f"WHEN '{int(old)}' THEN '{int(new)}'" for old, new in devices.items())
    return f"CASE {prefix} {cases} ELSE {prefix} END || substr({column}, instr({column}, ':'))"


def has_device(db, schema, device):
    # The kind comes first in the index on identities.
    return any(db.execute(
        f"SELECT 1 FROM {schema}.entry_identities WHERE kind = ? AND device = ? LIMIT 1", (kind, str(device))
    ).fetchone() for kind in ("dir", "hidden_dir", "file"))


def update_devices(db, folders):
    """Bring the device numbers of an index up to date for the volumes of the given folders.

    Folders are rows of path, stored device, stored inode and creation time.
    """
    devices = {}
    for path, device, inode, created in folders:
        if device is None:
            continue
        try:
            info = filesystem.metadata(path)
        except OSError:
            continue
        birth = getattr(info, "st_birthtime", None)
        # Linux reports no creation time. There the inodes of all parent folders are still checked on opening.
        if info.st_dev != int(device) and info.st_ino == int(inode) and (None in (birth, created) or birth == created):
            devices[int(device)] = info.st_dev
    # The new number may already belong to another indexed volume. Then nothing can be told apart.
    if not devices or any(new not in devices and has_device(db, "main", new) for new in devices.values()):
        return
    cases = " ".join(f"WHEN '{old}' THEN '{new}'" for old, new in devices.items())
    known = ", ".join(f"'{old}'" for old in devices)
    for table in ("entry_identities", "hidden_links"):
        db.execute(f"UPDATE {table} SET device = CASE device {cases} END WHERE device IN ({known})")
    for table in ("nodes", "full_scan_baseline"):
        if any(row[1] == "move_key" for row in db.execute(f"PRAGMA table_info({table})")):
            db.execute(f"UPDATE {table} SET move_key = {renumber('move_key', devices)} WHERE move_key IS NOT NULL")
