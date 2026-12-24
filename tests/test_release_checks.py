"""Release checks must notice every archive that does not match the checkout, without running its programs."""

import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from desktop.distribution import add_legal, stage
from desktop.toolchain import make_zip
from desktop.verify import APP, DATA, LEGAL_FILES, WINDOWS_EXE, verify
from treex.api.assets import copy_web

PROJECT = Path(__file__).resolve().parent.parent
PLATFORMS = ("macos", "windows", "linux")
NAMES = {"macos": "Treex-macOS-arm64.zip", "windows": "Treex-Windows-x64.zip", "linux": "Treex-Linux-arm64.zip"}
RECORD = "backend-sources.json"
MAC_BACKEND = "Contents/Resources/backend/"
LINUX_INTERNAL = "Treex/_internal/"
SYMLINKS = unittest.skipIf(os.name == "nt", "creating symlinks on Windows requires extra privileges")


def zipped(files, executables=()):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, content in files.items():
            info = ZipInfo(name)
            info.external_attr = (0o100755 if name in executables else 0o100644) << 16
            archive.writestr(info, content)
    return stream.getvalue()


def contents(folder, prefix=""):
    return {prefix + path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def pe_header():
    header = bytearray(256)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, 128)
    header[128:134] = b"PE\0\0\x64\x86"
    header[152:154] = b"\x0b\x02"
    struct.pack_into("<H", header, 220, 2)
    return bytes(header)


def elf_header():
    header = bytearray(64)
    header[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", header, 18, 183)
    return bytes(header)


def run_tool(command, *args, **kwargs):
    if Path(command[0]).name not in ("lipo", "codesign"):
        raise AssertionError(f"Unexpected program: {command}")
    empty = "" if kwargs.get("text") or kwargs.get("encoding") else b""
    return subprocess.CompletedProcess(command, 0, empty, empty)


class Release:
    """A synthetic archive. `outer` holds names in the ZIP, `inner` the application itself."""

    def __init__(self, platform, source, legal):
        self.platform = platform
        self.outer = {"Treex/": b"", DATA: b"", **contents(legal, "Treex/")}
        self.record = None
        staged = contents(source)
        web = {name: data for name, data in staged.items() if name.startswith("web/")}
        library = zipped({"sqlite3/__init__.pyc": b"x", "json/__init__.pyc": b"x"})
        if platform == "windows":
            binaries = ("python.exe", "python3.dll", "python314.dll", "sqlite3.dll", "_sqlite3.pyd")
            self.inner = {**staged, **dict.fromkeys(binaries, pe_header()), "python314.zip": library,
                          "python314._pth": b"python314.zip\n.\n"}
            self.executables = set()
            self.required = {*binaries, "python314.zip", "python314._pth"}
            self.web = "web/"
        elif platform == "macos":
            self.executables = {"Contents/MacOS/Treex", MAC_BACKEND + "treex-backend"}
            self.required = self.executables | {"Contents/Info.plist"}
            self.inner = {
                **dict.fromkeys(self.executables, b"program"),
                "Contents/Info.plist": (PROJECT / "desktop/macos/Info.plist").read_bytes(),
                "Contents/Resources/Treex.icns": b"icon",
                MAC_BACKEND + "_internal/base_library.zip": library,
                MAC_BACKEND + "_internal/_sqlite3.so": b"library",
                MAC_BACKEND + "_internal/libpython3.14.dylib": b"library",
                **{"Contents/Resources/" + name: data for name, data in web.items()},
            }
            self.web = "Contents/Resources/web/"
            self.record = MAC_BACKEND + "_internal/" + RECORD
        else:
            self.executables = {"Treex/Treex"}
            self.outer["Treex/Treex"] = elf_header()
            self.required = {"base_library.zip", "_sqlite3.so", "linux_window.py"}
            self.inner = {
                **web, "linux_window.py": staged["linux_window.py"], "base_library.zip": library,
                "_sqlite3.so": elf_header(), "libpython3.14.so": elf_header(),
            }
            self.web = "web/"
            self.record = RECORD
        if self.record and RECORD in staged:
            self.inner[self.record] = staged[RECORD]

    def write(self, folder):
        """Return the arguments for verify."""
        path = folder / NAMES[self.platform]
        if self.platform == "windows":
            path.write_bytes(zipped({**self.outer, WINDOWS_EXE: pe_header() + zipped(self.inner)}))
            return {"path": path}
        prefix = APP if self.platform == "macos" else LINUX_INTERNAL
        executables = self.executables | {prefix + name for name in self.executables}
        path.write_bytes(zipped({**self.outer, **{prefix + name: data for name, data in self.inner.items()}},
                                executables))
        if self.platform == "linux":
            return {"path": path}
        app = folder / "Treex.app"
        shutil.rmtree(app, ignore_errors=True)
        for name, data in self.inner.items():
            target = app / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(0o755 if name in self.executables else 0o644)
        return {"path": path, "app": app}


class ReleaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        storage = tempfile.TemporaryDirectory()
        cls.addClassCleanup(storage.cleanup)
        base = Path(storage.name)
        cls.legal = base / "legal"
        cls.legal.mkdir()
        add_legal(cls.legal)
        cls.sources = {platform: base / platform for platform in PLATFORMS}
        for platform, folder in cls.sources.items():
            stage(platform, folder)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def release(self, platform, source=None):
        return Release(platform, source or self.sources[platform], self.legal)

    def check(self, release):
        with patch("desktop.verify.subprocess.run", side_effect=run_tool):
            verify(release.platform, **release.write(self.root))

    def assert_rejected(self, release, errors=ValueError):
        with self.assertRaises(errors):
            self.check(release)

    def assert_changes_rejected(self, platform, changes):
        for description, change in changes.items():
            with self.subTest(platform=platform, change=description):
                release = self.release(platform)
                change(release)
                self.assert_rejected(release)

    def checkout(self, name):
        folder = self.root / name
        for part in ("treex", "web", "desktop"):
            shutil.copytree(PROJECT / part, folder / part, ignore=shutil.ignore_patterns("__pycache__"))
        return folder


class ArchiveTests(ReleaseCase):
    def test_correct_archive_is_accepted(self):
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                self.check(self.release(platform))

    def test_viewer_differences_are_rejected(self):
        for platform in PLATFORMS:
            self.assert_changes_rejected(platform, {
                "changed": lambda release: release.inner.update({release.web + "app.js": b"old"}),
                "changed nested": lambda release: release.inner.update({release.web + "shared/i18n.js": b"old"}),
                "missing": lambda release: release.inner.pop(release.web + "shared/format.js"),
                "missing manifest": lambda release: release.inner.pop(release.web + "manifest.json"),
                "extra": lambda release: release.inner.update({release.web + "extra.js": b"extra"}),
            })

    def test_legal_differences_are_rejected(self):
        self.assertEqual(LEGAL_FILES, {"Treex/LICENSE.txt", "Treex/NOTICE.txt"})
        for platform in PLATFORMS:
            for name in sorted(LEGAL_FILES):
                self.assert_changes_rejected(platform, {
                    f"{name} missing": lambda release: release.outer.pop(name),
                    f"{name} changed": lambda release: release.outer.update({name: b"Other terms"}),
                })

    def test_unexpected_top_level_files_are_rejected(self):
        for platform in PLATFORMS:
            for name in ("Treex/notes.txt", "notes.txt", "Treex/Extra/notes.txt"):
                self.assert_changes_rejected(platform, {name: lambda release: release.outer.update({name: b"notes"})})

    def test_missing_data_folder_is_rejected(self):
        for platform in PLATFORMS:
            self.assert_changes_rejected(platform, {"no data folder": lambda release: release.outer.pop(DATA)})

    def test_missing_required_files_are_rejected(self):
        for platform in PLATFORMS:
            for name in sorted(self.release(platform).required):
                with self.subTest(platform=platform, name=name):
                    release = self.release(platform)
                    del release.inner[name]
                    self.assert_rejected(release, (ValueError, FileNotFoundError))
        self.assert_changes_rejected("linux", {"no program": lambda release: release.outer.pop("Treex/Treex")})

    def test_windows_library_needs_sqlite_and_json(self):
        for name in ("sqlite3/__init__.pyc", "json/__init__.pyc"):
            library = zipped(dict.fromkeys({"sqlite3/__init__.pyc", "json/__init__.pyc"} - {name}, b"x"))
            self.assert_changes_rejected("windows", {
                f"no {name}": lambda release: release.inner.update({"python314.zip": library}),
            })

    def test_missing_execute_permission_is_rejected(self):
        for platform in ("macos", "linux"):
            for name in sorted(self.release(platform).executables):
                self.assert_changes_rejected(platform, {name: lambda release: release.executables.discard(name)})

    def test_embedded_windows_backend_differences_are_rejected(self):
        self.assert_changes_rejected("windows", {
            "backend changed": lambda release: release.inner.update({"backend.py": b"old"}),
            "backend missing": lambda release: release.inner.pop("backend.py"),
            "module changed": lambda release: release.inner.update({"treex/api/routes.py": b"old"}),
            "module missing": lambda release: release.inner.pop("treex/api/routes.py"),
            "module added": lambda release: release.inner.update({"treex/api/extra.py": b"extra"}),
        })


class BackendSourcesTests(ReleaseCase):
    def test_archive_built_from_other_sources_is_rejected(self):
        entry_points = ("desktop/backend.py", "desktop/linux/linux_backend.py")
        changes = {
            "module changed": lambda old: (old / "treex/api/routes.py").write_text("old = True\n"),
            "module missing": lambda old: (old / "treex/api/validation.py").unlink(),
            "module added": lambda old: (old / "treex/api/extra.py").write_text("extra = True\n"),
            "entry point changed": lambda old: [(old / name).write_text("old = True\n") for name in entry_points],
        }
        for description, change in changes.items():
            old = self.checkout(description)
            change(old)
            for platform in PLATFORMS:
                with self.subTest(platform=platform, change=description):
                    source = self.root / f"{description}-{platform}"
                    stage(platform, source, old)
                    self.assert_rejected(self.release(platform, source))

    def test_modules_of_other_systems_do_not_matter(self):
        for platform, module in (("macos", "windows"), ("windows", "linux"), ("linux", "macos")):
            with self.subTest(platform=platform):
                other = self.checkout(f"checkout-{platform}")
                (other / f"treex/platforms/{module}.py").write_text("other = True\n")
                source = self.root / platform
                stage(platform, source, other)
                self.check(self.release(platform, source))

    def test_changed_linux_window_is_rejected(self):
        self.assert_changes_rejected("linux", {
            "window changed": lambda release: release.inner.update({"linux_window.py": b"old = True\n"}),
        })

    def recorded(self, platform):
        path = self.sources[platform] / RECORD
        self.assertTrue(path.is_file(), "stage wrote no record of the backend sources")
        return json.loads(path.read_text(encoding="utf-8"))

    def test_stage_records_every_backend_source(self):
        for platform, entry in (("macos", "backend.py"), ("linux", "linux_backend.py")):
            with self.subTest(platform=platform):
                record = self.recorded(platform)
                source = self.sources[platform]
                modules = [path.relative_to(source).as_posix() for path in (source / "treex").rglob("*.py")]
                self.assertIn("treex/api/routes.py", modules)
                for name in (entry, *modules):
                    self.assertEqual(record.get(name), hashlib.sha256((source / name).read_bytes()).hexdigest(), name)

    def test_archive_without_a_record_is_rejected(self):
        for platform in ("macos", "linux"):
            with self.subTest(platform=platform):
                release = self.release(platform)
                release.inner.pop(release.record, None)
                self.assert_rejected(release)

    def test_different_record_is_rejected(self):
        module = "treex/api/routes.py"
        for platform in ("macos", "linux"):
            for description, change in {
                "changed": lambda record: {**record, module: hashlib.sha256(b"old").hexdigest()},
                "incomplete": lambda record: {name: value for name, value in record.items() if name != module},
                "extended": lambda record: {**record, "treex/api/extra.py": hashlib.sha256(b"").hexdigest()},
                "empty": lambda record: {},
                "another type": lambda record: [],
            }.items():
                with self.subTest(platform=platform, record=description):
                    release = self.release(platform)
                    release.inner[release.record] = json.dumps(change(self.recorded(platform))).encode()
                    self.assert_rejected(release)
            with self.subTest(platform=platform, record="damaged"):
                release = self.release(platform)
                release.inner[release.record] = b"{"
                self.assert_rejected(release)


class PackagingInputTests(ReleaseCase):
    @SYMLINKS
    def test_zip_refuses_links_that_lead_outside(self):
        source = self.root / "staging"
        # The neighbour shares a name prefix with the packed folder.
        outside = self.root / "staging-private"
        outside.mkdir()
        (outside / "secret").write_text("secret")
        for target in (outside / "secret", outside, Path("../../staging-private/secret")):
            with self.subTest(target=str(target)):
                shutil.rmtree(source, ignore_errors=True)
                (source / "Treex").mkdir(parents=True)
                (source / "Treex/link").symlink_to(target)
                self.assertTrue((source / "Treex/link").exists())
                with self.assertRaises(ValueError):
                    make_zip(source, self.root / "output.zip")

    @SYMLINKS
    def test_zip_accepts_links_inside_the_folder(self):
        source = self.root / "staging"
        (source / "Treex").mkdir(parents=True)
        (source / "Treex/file").write_text("content")
        (source / "Treex/link").symlink_to("file")
        output = self.root / "output.zip"
        make_zip(source, output)
        with ZipFile(output) as archive:
            self.assertIn("Treex/link", archive.namelist())

    def viewer(self, name, file):
        web = self.root / name / "web"
        web.mkdir(parents=True)
        (web / "manifest.json").write_text(json.dumps({"/": {"file": file, "mime": "text/html"}}))
        return web

    def test_viewer_with_regular_files_is_copied(self):
        web = self.viewer("regular", "index.html")
        (web / "index.html").write_text("viewer")
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                copy_web(web, self.root / platform, platform)
                self.assertEqual((self.root / platform / "index.html").read_text(), "viewer")

    @SYMLINKS
    def test_viewer_links_are_refused(self):
        web = self.viewer("linked", "index.html")
        secret = self.root / "secret"
        secret.write_text("secret")
        (web / "index.html").symlink_to(secret)
        for platform in PLATFORMS:
            with self.subTest(platform=platform), self.assertRaises(ValueError):
                copy_web(web, self.root / platform, platform)

    def test_viewer_paths_outside_the_folder_are_refused(self):
        secret = self.root / "secret"
        secret.write_text("secret")
        for number, name in enumerate(("../../secret", "assets/../../../secret", secret.as_posix())):
            web = self.viewer(f"viewer-{number}", name)
            (web / "assets").mkdir()
            for platform in PLATFORMS:
                with self.subTest(file=name, platform=platform), self.assertRaises(ValueError):
                    copy_web(web, self.root / f"output-{number}-{platform}", platform)

    @SYMLINKS
    def test_linked_python_sources_are_refused(self):
        secret = self.root / "secret.py"
        secret.write_text("secret = True\n")
        for name, platforms in (("treex/api/routes.py", PLATFORMS), ("desktop/backend.py", ("macos", "windows")),
                                ("desktop/linux/linux_backend.py", ("linux",))):
            checkout = self.checkout(Path(name).stem)
            (checkout / name).unlink()
            (checkout / name).symlink_to(secret)
            for platform in platforms:
                with self.subTest(source=name, platform=platform), self.assertRaises(ValueError):
                    stage(platform, self.root / f"{Path(name).stem}-{platform}", checkout)


if __name__ == "__main__":
    unittest.main()
