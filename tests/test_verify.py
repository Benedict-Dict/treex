"""Regression checks for release validation without launching desktop binaries."""

import io
import struct
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from desktop.distribution import BACKEND_SOURCES, add_legal, stage
from desktop.verify import DATA, check_zip, compare_files, verify, windows_payload


def make_zip(files):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return stream.getvalue()


class VerifyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_rejects_data_in_portable_folder(self):
        for platform in ("macos", "windows", "linux"):
            with self.subTest(platform=platform):
                archive = self.root / "sample.zip"
                archive.write_bytes(make_zip({DATA: b"", DATA + "index.sqlite": b"private"}))
                with self.assertRaisesRegex(ValueError, "empty Treex Data"):
                    verify(platform, archive)

    def test_rejects_bad_crc_and_ambiguous_names(self):
        damaged = make_zip({"asset": b"original"}).replace(b"original", b"modified")
        with ZipFile(io.BytesIO(damaged)) as archive, self.assertRaisesRegex(ValueError, "CRC"):
            check_zip(archive)
        for path in ("../asset", "/asset", "web//app.js", "web\\app.js"):
            with self.subTest(path=path), ZipFile(io.BytesIO(make_zip({"asset": b""}))) as archive:
                # ZipFile replaces backslashes on Windows, so set the name after reading.
                archive.infolist()[0].filename = path
                with self.assertRaisesRegex(ValueError, "invalid ZIP path"):
                    check_zip(archive)

    def test_detects_missing_changed_and_unexpected_files(self):
        (self.root / "app.js").write_bytes(b"current")
        for files, issue in (({}, "Missing"), ({"app.js": b"old"}, "differs"),
                             ({"app.js": b"current", "extra": b"extra"}, "Unexpected")):
            with self.subTest(issue=issue), ZipFile(io.BytesIO(make_zip(files))) as archive:
                with self.assertRaisesRegex(ValueError, issue):
                    compare_files(archive, self.root, exact=True)

    def test_linux_architecture_resources_and_permissions(self):
        source = self.root / "source"
        stage("linux", source)
        path = self.root / "Treex-Linux-arm64.zip"
        header = bytearray(64)
        header[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<H", header, 18, 183)
        internal = "Treex/_internal/"

        legal = self.root / "legal"
        legal.mkdir()
        add_legal(legal)

        def package(*, mode=0o755, sqlite=True, web=True, notice=True, sources=(source / BACKEND_SOURCES).read_bytes()):
            with ZipFile(path, "w") as archive:
                archive.writestr(DATA, b"")
                archive.write(legal / "LICENSE.txt", "Treex/LICENSE.txt")
                if notice:
                    archive.write(legal / "NOTICE.txt", "Treex/NOTICE.txt")
                executable = ZipInfo("Treex/Treex")
                executable.external_attr = (0o100000 | mode) << 16
                archive.writestr(executable, header)
                archive.writestr(internal + "libpython3.11.so", header)
                archive.writestr(internal + "base_library.zip", make_zip({"os.pyc": b"test"}))
                archive.write(source / "linux_window.py", internal + "linux_window.py")
                if sources is not None:
                    archive.writestr(internal + BACKEND_SOURCES, sources)
                if sqlite:
                    archive.writestr(internal + "_sqlite3.so", header)
                if web:
                    for asset in (source / "web").rglob("*"):
                        if asset.is_file():
                            archive.write(asset, internal + asset.relative_to(source).as_posix())

        package()
        verify("linux", path)
        wrong = self.root / "Treex-Linux-x64.zip"
        path.rename(wrong)
        with self.assertRaisesRegex(ValueError, "x64"):
            verify("linux", wrong)
        for options, message in (({"mode": 0o644}, "execute"), ({"sqlite": False}, "SQLite"),
                                 ({"web": False}, "Missing file"), ({"notice": False}, "NOTICE.txt"),
                                 ({"sources": None}, BACKEND_SOURCES), ({"sources": b"{}"}, "other sources")):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, message):
                package(**options)
                verify("linux", path)

    def test_payload_inside_gui_executable(self):
        header = bytearray(256)
        header[:2] = b"MZ"
        struct.pack_into("<I", header, 60, 128)
        header[128:134] = b"PE\0\0\x64\x86"
        header[152:154] = b"\x0b\x02"
        struct.pack_into("<H", header, 220, 2)
        payload = make_zip({"web/app.js": b"test"})
        exe = header + payload + b"trailing data PK\x05\x06"
        self.assertEqual(windows_payload(exe).read(), payload)
        with self.assertRaisesRegex(ValueError, "embedded"):
            windows_payload(header)
        for offset in (132, 220):
            with self.subTest(offset=offset):
                invalid = exe.copy()
                invalid[offset] = 0
                with self.assertRaisesRegex(ValueError, "x64"):
                    windows_payload(invalid)
