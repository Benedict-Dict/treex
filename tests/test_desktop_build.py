"""Desktop staging and rollback checks using disposable build trees."""

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from desktop import build
from desktop.distribution import stage
from desktop.macos.build_macos import merge_python, minimum_version
from desktop.macos.publish_macos import publish
from desktop.toolchain import download, make_zip, save_archive, write_checksums


class DesktopBuildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_platform_sources_and_shared_packages(self):
        for name in ("desktop/backend.py", "desktop/linux/linux_backend.py",
                     "treex/new_package/nested/shared.py",
                     "treex/applications/catalog.py", "treex/platforms/windows.py", "treex/platforms/macos.py",
                     "treex/platforms/linux.py", "treex/platforms/posix.py", "treex/cli/desktop_backend.py",
                     "desktop/linux/linux_window.py", "web/index.html"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        (self.root / "web/manifest.json").write_text('{"/":{"file":"index.html","mime":"text/html"}}')
        for platform, entry in (("macos", "backend.py"), ("windows", "backend.py"),
                                ("linux", "linux_backend.py")):
            with self.subTest(platform=platform):
                output = self.root / platform
                stage(platform, output, self.root)
                files = {p.relative_to(output).as_posix() for p in output.rglob("*.py")}
                expected = {entry, "treex/new_package/nested/shared.py",
                            "treex/platforms/posix.py", f"treex/platforms/{platform}.py"}
                expected.add("treex/cli/desktop_backend.py")
                if platform == "linux":
                    expected.add("linux_window.py")
                if platform == "macos":
                    expected.add("treex/applications/catalog.py")
                self.assertEqual(files, expected)
                self.assertTrue((output / "web/index.html").is_file())

    def prepare_release(self):
        self.dist = self.root / "dist"
        self.data = self.dist / "Treex Data"
        self.app = self.root / "Treex.app"
        self.archive = self.root / "Treex-macOS-test.zip"
        for folder, version in ((self.dist, "old"), (self.root, "new")):
            app = folder / self.app.name
            app.mkdir(parents=True)
            (app / "version").write_text(version)
            (folder / self.archive.name).write_text(version)

    def assert_release(self, version):
        self.assertEqual((self.dist / self.app.name / "version").read_text(), version)
        self.assertEqual((self.dist / self.archive.name).read_text(), version)
        self.assertFalse(list(self.dist.glob(".treex-previous-*")))

    def test_data_path_conflict_keeps_previous_release(self):
        self.prepare_release()
        self.data.write_text("keep")
        with self.assertRaises(FileExistsError):
            publish(self.app, self.archive, self.dist)
        self.assert_release("old")
        self.assertEqual(self.data.read_text(), "keep")

    def test_failed_archive_replace_restores_app_and_allows_retry(self):
        self.prepare_release()
        self.data.mkdir()
        marker = self.data / "saved"
        marker.write_text("keep")
        replace = os.replace

        def fail_archive(source, target):
            if source == self.archive:
                raise PermissionError("archive busy")
            replace(source, target)

        with patch("desktop.macos.publish_macos.os.replace", side_effect=fail_archive):
            with self.assertRaisesRegex(PermissionError, "archive busy"):
                publish(self.app, self.archive, self.dist)
        self.assert_release("old")
        publish(self.app, self.archive, self.dist)
        self.assert_release("new")
        self.assertEqual(marker.read_text(), "keep")

    def test_second_architecture_keeps_archives_together(self):
        self.prepare_release()
        output = self.dist / "x86_64"
        publish(self.app, self.archive, output, self.dist)
        self.assertEqual((output / self.app.name / "version").read_text(), "new")
        self.assertEqual((self.dist / self.app.name / "version").read_text(), "old")
        self.assertEqual((self.dist / self.archive.name).read_text(), "new")

    def test_download_replaces_damaged_copy_and_rejects_wrong_content(self):
        source = self.root / "source"
        source.write_bytes(b"tool")
        checksum = hashlib.sha256(b"tool").hexdigest()
        target = self.root / "cache/tool"
        download(source.as_uri(), checksum, target)
        target.write_bytes(b"damaged")
        download(source.as_uri(), checksum, target)
        self.assertEqual(target.read_bytes(), b"tool")
        with patch("desktop.toolchain.urllib.request.urlopen", side_effect=AssertionError("network")):
            download(source.as_uri(), checksum, target)
        source.write_bytes(b"replaced")
        target.unlink()
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            download(source.as_uri(), checksum, target)
        self.assertEqual(list(target.parent.iterdir()), [])

    def test_minimum_macos_follows_the_bundled_python(self):
        modern = "  cmd LC_BUILD_VERSION\n  minos {}\n  sdk 26.0\n  ntools 1\n  tool LD\n  version 1115.7.3\n"
        legacy = "  cmd LC_VERSION_MIN_MACOSX\n  version {}\n  sdk 14.0\n"
        for report, minimum, expected in (
            (modern.format("26.2"), "12.0", "26.2"), (modern.format("11.0"), "13.0", "13.0"),
            (legacy.format("10.15"), "13.0", "13.0"), (legacy.format("14.0"), "13.0", "14.0"),
        ):
            with self.subTest(report=report), patch("desktop.macos.build_macos.subprocess.check_output",
                                                    side_effect=["/python\n", report]) as output:
                self.assertEqual(minimum_version("python", minimum, "arm64"), expected)
                # A merged Python has one minimum per architecture.
                command = output.call_args.args[0]
                self.assertEqual(command[command.index("-arch") + 1], "arm64")

    def python_folder(self, machine):
        folder = self.root / machine
        (folder / "bin").mkdir(parents=True)
        (folder / "lib").mkdir()
        subprocess.run(["xcrun", "clang", "-arch", machine, "-x", "c", "-", "-o", folder / "bin/python3.11"],
                       input=b"int main(void) { return 0; }", check=True)
        (folder / "bin/python3").symlink_to("python3.11")
        (folder / "lib/os.py").write_text("shared")
        return folder

    @unittest.skipUnless(sys.platform == "darwin", "Apple tools")
    def test_merged_python_runs_on_both_architectures(self):
        intel, silicon = self.python_folder("x86_64"), self.python_folder("arm64")
        output = self.root / "merged"
        merge_python(intel, silicon, output)
        binary = output / "bin/python3.11"
        for machine in ("x86_64", "arm64"):
            subprocess.run(["xcrun", "lipo", binary, "-verify_arch", machine], check=True)
        self.assertTrue(os.access(binary, os.X_OK))
        self.assertEqual(os.readlink(output / "bin/python3"), "python3.11")
        self.assertEqual((output / "lib/os.py").read_text(), "shared")
        self.assertEqual({p.name for p in output.rglob("*")}, {"bin", "lib", "python3", "python3.11", "os.py"})

    @unittest.skipUnless(sys.platform == "darwin", "Apple tools")
    def test_python_without_a_matching_binary_is_not_merged(self):
        intel, silicon = self.python_folder("x86_64"), self.python_folder("arm64")
        (silicon / "bin/python3.11").rename(silicon / "bin/other")
        with self.assertRaisesRegex(ValueError, "python3.11"):
            merge_python(intel, silicon, self.root / "merged")

    def test_zip_keeps_empty_folders_and_every_archive_gets_a_checksum(self):
        staging = self.root / "staging"
        (staging / "Treex/Treex Data").mkdir(parents=True)
        (staging / "Treex/Treex").write_bytes(b"app")
        archive = self.root / "Treex-Linux-x64.zip"
        make_zip(staging, archive)
        with ZipFile(archive) as saved:
            self.assertEqual(set(saved.namelist()), {"Treex/", "Treex/Treex", "Treex/Treex Data/"})
        (self.root / "Treex-Windows-x64.zip").write_bytes(b"windows")
        write_checksums(self.root)
        for path in (archive, self.root / "Treex-Windows-x64.zip"):
            expected = f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
            # sha256sum rejects names that end with a carriage return.
            self.assertEqual((self.root / f"{path.stem}.sha256.txt").read_bytes(), expected.encode())

    def test_unsupported_targets_stop_before_building(self):
        for arguments, host, message in (
            (["macos"], "win32", "require a Mac"), (["all"], "linux", "require a Mac"),
            (["windows", "--arch", "arm64"], "linux", "only x64"), (["all", "--arch", "x64"], "darwin", "does not apply"),
            (["macos", "--arch", "x64"], "darwin", "requires --release"),
        ):
            with self.subTest(arguments=arguments), patch.object(sys, "argv", ["build", *arguments]), \
                    patch.object(build.sys, "platform", host), patch.object(build, "current_arch", return_value="arm64"), \
                    patch.object(build, "build", side_effect=AssertionError("started")), \
                    patch("sys.stderr") as stderr, self.assertRaises(SystemExit):
                build.main()
            self.assertIn(message, "".join(call.args[0] for call in stderr.write.call_args_list))

    def test_all_builds_five_releases(self):
        with patch.object(sys, "argv", ["build", "all"]), patch.object(build.sys, "platform", "darwin"), \
                patch.object(build, "write_checksums") as checksums, patch.object(build, "build") as run:
            build.main()
        self.assertEqual({call.args for call in run.call_args_list}, {
            ("macos", "arm64", True), ("macos", "x64", True), ("windows", "x64", True),
            ("linux", "arm64", True), ("linux", "x64", True),
        })
        self.assertEqual(checksums.call_count, 5)

    def test_archive_is_saved_across_disks(self):
        self.prepare_release()
        replace = os.replace

        def same_disk_only(source, target):
            if Path(source).parent != Path(target).parent:
                raise OSError(18, "Invalid cross-device link")
            replace(source, target)

        with patch("desktop.toolchain.os.replace", side_effect=same_disk_only):
            save_archive(self.archive, self.dist)
        self.assertEqual((self.dist / self.archive.name).read_text(), "new")
        self.assertEqual(list(self.dist.glob(".*")), [])
