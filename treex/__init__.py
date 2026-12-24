"""Treex local disk explorer."""

from pathlib import Path

# Repeated only in pyproject.toml, which the release workflow compares with the tag.
__version__ = "0.1.0"

# The source checkout and the portable Windows runtime share this layout.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
