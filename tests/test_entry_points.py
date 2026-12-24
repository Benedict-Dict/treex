"""Check module entry points and development commands outside the checkout."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "scripts/dev.py"


class EntryPointTests(unittest.TestCase):
    def test_module_and_dev_help(self):
        with tempfile.TemporaryDirectory() as directory:
            for task, module, option in (("backend", "treex.cli.desktop_backend", "--data-dir"),
                                         ("scan", "treex.scanning.scan", "--progress")):
                with self.subTest(task=task):
                    direct = subprocess.check_output([sys.executable, "-m", module, "--help"], cwd=ROOT)
                    forwarded = subprocess.check_output([sys.executable, DEV, task, "--help"], cwd=directory)
                    self.assertIn(option.encode(), direct)
                    self.assertEqual(forwarded, direct)

    def test_scan_resolves_paths_from_caller(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "files").mkdir()
            (root / "files/example.txt").write_text("example")
            subprocess.run([sys.executable, DEV, "scan", "--root", "files", "--db", "index.sqlite"],
                           cwd=root, check=True, stdout=subprocess.PIPE)
            self.assertTrue((root / "index.sqlite").is_file())
