"""Publish the macOS app and archive together, preserving the portable data folder."""

import os
import shutil
import tempfile
from pathlib import Path


def publish(app, archive, destination, archives=None):
    destination.mkdir(parents=True, exist_ok=True)
    installed = destination / app.name
    output = (archives or destination) / archive.name
    if not app.is_dir() or not archive.is_file():
        raise FileNotFoundError("Missing staged app or archive")
    if installed.is_symlink() or (installed.exists() and not installed.is_dir()):
        raise ValueError(f"Expected an application directory: {installed}")
    if output.is_symlink() or (output.exists() and not output.is_file()):
        raise ValueError(f"Expected a ZIP file: {output}")
    (destination / "Treex Data").mkdir(exist_ok=True)

    # Keep the backup outside the build script's disposable working directory.
    backup = Path(tempfile.mkdtemp(prefix=".treex-previous-", dir=destination))
    previous = backup / app.name
    replaced = False
    try:
        if installed.exists():
            os.replace(installed, previous)
        os.replace(app, installed)
        replaced = True
        os.replace(archive, output)
    except BaseException:
        try:
            if replaced:
                os.replace(installed, app)
            if previous.exists():
                os.replace(previous, installed)
        except OSError as error:
            raise RuntimeError(f"Rollback failed. Check {installed} and {backup}") from error
        backup.rmdir()
        raise
    shutil.rmtree(backup)
