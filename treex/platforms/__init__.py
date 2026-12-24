"""Select the filesystem implementation for the current host."""

import sys

if sys.platform == "darwin":
    from . import macos as filesystem
elif sys.platform == "win32":
    from . import windows as filesystem
elif sys.platform == "linux":
    from . import linux as filesystem
else:
    from . import posix as filesystem

__all__ = ["filesystem"]
