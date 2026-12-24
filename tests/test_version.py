"""Keep every published version number in step with the package."""

import plistlib
import tomllib
import unittest

import treex


class VersionTests(unittest.TestCase):
    def test_package_metadata_matches_the_application(self):
        # The release workflow compares the tag with pyproject.toml, the builds use the package.
        project = tomllib.loads((treex.PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertRegex(treex.__version__, r"^(0|[1-9]\d*)(\.(0|[1-9]\d*)){2}$")
        self.assertEqual(project["version"], treex.__version__)

    def test_macos_template_leaves_the_version_to_the_build(self):
        info = plistlib.loads((treex.PROJECT_ROOT / "desktop/macos/Info.plist").read_bytes())
        self.assertNotIn("CFBundleShortVersionString", info)
        self.assertNotIn("CFBundleVersion", info)
