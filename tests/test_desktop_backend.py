"""Integration checks for the same pipe protocol used by all desktop hosts."""

import errno
import json
import os
import select
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from treex import __version__
from treex.api.preferences import read_preferences, save_preferences
from treex.api.routes import TreexAPI
from treex.cli.desktop_backend import serve


class SlowAPI:
    read_routes = TreexAPI.read_routes
    scan_routes = TreexAPI.scan_routes
    action_routes = TreexAPI.action_routes

    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.closed = threading.Event()
        self.scans = SimpleNamespace(close=lambda *, cancel: self.closed.set())

    def get_resource(self, path, query, generation=None):
        if path == "/api/search":
            self.started.set()
            self.release.wait(10)
        return {"path": path}

    def action(self, path, query, generation):
        return {"path": path}


@unittest.skipIf(os.name == "nt", "select does not support Windows pipes")
class RequestOrderTests(unittest.TestCase):
    def setUp(self):
        self.api = SlowAPI()
        incoming, self.requests = os.pipe()
        self.replies, outgoing = os.pipe()
        self.stdin = open(incoming, encoding="utf-8")
        self.stdout = open(outgoing, "w", encoding="utf-8")
        self.output = open(self.replies, "rb", buffering=0)
        self.addCleanup(self.output.close)
        self.addCleanup(self.stdout.close)
        self.addCleanup(self.stdin.close)
        for name in ("stdin", "stdout"):
            mock = patch.object(sys, name, getattr(self, name))
            mock.start()
            self.addCleanup(mock.stop)
        self.worker = threading.Thread(target=serve, args=(self.api, Path("unused")))
        self.worker.start()
        self.addCleanup(self.finish)

    def finish(self):
        self.api.release.set()
        if self.requests is not None:
            os.close(self.requests)
            self.requests = None
        self.worker.join(10)
        self.assertFalse(self.worker.is_alive())
        self.assertTrue(self.api.closed.is_set())

    def send(self, method, target, identifier=None):
        request = {"method": method, "target": target}
        if identifier is not None:
            request["id"] = identifier
        os.write(self.requests, json.dumps(request).encode() + b"\n")

    def ready(self, timeout):
        return bool(select.select([self.output], [], [], timeout)[0])

    def receive(self):
        self.assertTrue(self.ready(5), "No reply from the backend")
        return json.loads(self.output.readline())

    def test_numbered_scan_controls_overtake_a_slow_request(self):
        self.send("GET", "/api/search?q=slow", 1)
        self.assertTrue(self.api.started.wait(5))
        self.send("GET", "/api/overview", 2)
        self.send("POST", "/api/scan/cancel?job=x", 3)
        self.send("GET", "/api/scan/status", 4)
        self.assertEqual([self.receive()["id"], self.receive()["id"]], [3, 4])
        self.assertFalse(self.ready(0.1))
        self.api.release.set()
        self.assertEqual([self.receive()["id"], self.receive()["id"]], [1, 2])

    def test_unnumbered_requests_keep_their_order(self):
        self.send("GET", "/api/search?q=slow")
        self.assertTrue(self.api.started.wait(5))
        self.send("GET", "/api/scan/status")
        self.assertFalse(self.ready(0.1))
        self.api.release.set()
        first, second = self.receive(), self.receive()
        self.assertEqual([first["payload"]["path"], second["payload"]["path"]], ["/api/search", "/api/scan/status"])
        self.assertNotIn("id", first)


class BackendTests(unittest.TestCase):
    def test_session_lock_invalid_frames_and_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            command = [sys.executable, "-m", "treex.cli.desktop_backend", "--data-dir", folder, "--root", folder]
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
                def send(frame):
                    process.stdin.write(frame + b"\n")
                    process.stdin.flush()
                    return json.loads(process.stdout.readline())

                try:
                    # The padding keeps the long frame valid JSON, so only its length can be rejected.
                    status = b'{"method":"GET","target":"/api/scan/status"}'
                    self.assertEqual(send(status.ljust(65536))["status"], 200)
                    for invalid in [b"null", b"{", status.ljust(65537), b'{"method":"GET","target":"//remote/path"}',
                                    b'{"method":[],"target":"/api/scan/status"}']:
                        self.assertEqual(send(invalid)["status"], 400)
                    numbered = send(b'{"id":7,"method":[],"target":"/api/scan/status"}')
                    self.assertEqual((numbered["id"], numbered["status"]), (7, 400))
                    status = send(b'{"method":"GET","target":"/api/scan/status"}')
                    self.assertEqual(status["payload"]["state"], "idle")
                    self.assertEqual(status["payload"]["configured_root"], folder)
                    version = send(b'{"method":"GET","target":"/api/version"}')
                    self.assertEqual((version["status"], version["payload"]), (200, {"version": __version__}))
                    self.assertEqual(send(b'{"method":"GET","target":"/api/version?extra=1"}')["status"], 400)
                    second = subprocess.run(command, input=b"", capture_output=True, timeout=10)
                    self.assertNotEqual(second.returncode, 0)
                    self.assertEqual(send(b'{"method":"PUT","target":"/preferences","preferences":{"language":"en"}}')["status"], 200)
                finally:
                    process.stdin.close()
                    self.assertEqual(process.wait(timeout=10), 0)
            response = subprocess.check_output(command, input=b'{"method":"GET","target":"/preferences"}\n', timeout=10)
            self.assertEqual(json.loads(response)["payload"], {"language": "en"})
            self.assertFalse((Path(folder) / "index.sqlite").exists())


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.path = Path(storage.name) / "preferences.json"

    def test_damaged_file_falls_back_to_defaults(self):
        self.assertEqual(read_preferences(self.path), {})
        for content in (b"", b"{", b"[1]", b"\xff\xfe"):
            with self.subTest(content=content):
                self.path.write_bytes(content)
                self.assertEqual(read_preferences(self.path), {})

    def test_failed_save_keeps_the_previous_settings(self):
        save_preferences(self.path, {"language": "ru"})
        for value in ([], None, "text"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                save_preferences(self.path, value)
        with patch("treex.api.preferences.os.replace", side_effect=OSError(errno.ENOSPC, "No space")):
            with self.assertRaises(OSError):
                save_preferences(self.path, {"language": "en"})
        self.assertEqual(read_preferences(self.path), {"language": "ru"})
        self.assertEqual(os.listdir(self.path.parent), [self.path.name])
