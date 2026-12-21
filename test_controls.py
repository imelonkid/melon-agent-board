"""Run controls use the executor's last acknowledgement, never browser time."""
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

import board


class Controls(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.db"
        self.db = board.connect(self.path)
        self.addCleanup(self.db.close)
        self.key = ("job", "build", "a" * 32)
        self.request = dict(run=self.key[2], minutes=5, extra=0)
        board.append(self.db, self.key, "start")

    def timer(self, **values):
        settings = dict(mode="dynamic", idle_seconds=60, deadline_seconds=60,
                        max_seconds=600, controllable=True, extra_seconds=0)
        board.append(self.db, self.key, "step", timeout={**settings, **values})

    def test_no_double_extension_even_after_ack(self):
        self.timer()
        self.assertTrue(board.control(self.db, self.request)["pending"])
        with self.assertRaises(RuntimeError):
            board.control(self.db, self.request)
        self.timer(extra_seconds=300, max_seconds=900)
        with self.assertRaises(RuntimeError):
            board.control(self.db, self.request)
        board.control(self.db, dict(self.request, extra=300, minutes=10))
        self.assertEqual(self.db.execute("SELECT extra,stop FROM run_controls").fetchone(), (900, 0))
        board.control(self.db, dict(self.request, minutes=0))
        with self.assertRaises(RuntimeError):
            board.control(self.db, dict(self.request, minutes=0))
        board.append(self.db, self.key, "failed")
        with self.assertRaisesRegex(RuntimeError, "不在执行"):
            board.control(self.db, self.request)

    def test_fixed_named_profile_can_only_stop(self):
        self.timer(mode="fixed", profile="review", idle_seconds=600, deadline_seconds=600)
        with self.assertRaises(RuntimeError):
            board.control(self.db, self.request)
        board.control(self.db, dict(self.request, minutes=0))

    def test_capability_and_ceiling(self):
        self.timer(controllable=False)
        with self.assertRaises(RuntimeError):
            board.control(self.db, dict(self.request, minutes=0))
        self.timer(max_seconds=86300)
        with self.assertRaisesRegex(RuntimeError, "24"):
            board.control(self.db, self.request)
        for value in (False, 1, "10"):
            with self.assertRaises(ValueError):
                board.control(self.db, dict(self.request, minutes=value))

    def test_loopback_only_and_conflict(self):
        self.timer()
        with board.ThreadingHTTPServer(("127.0.0.1", 0), board.Handler) as server:
            server.path = self.path
            thread = Thread(target=server.serve_forever, args=(0.02,))
            thread.start()
            try:
                origin = "http://127.0.0.1:" + str(server.server_port)
                for source, status in (("https://example.org", 403), (origin, 200), (origin, 409)):
                    with closing(HTTPConnection(*server.server_address, timeout=5)) as conn:
                        conn.request("POST", "/control", json.dumps(self.request), {
                            "Origin": source, "X-Board-Action": "1", "Content-Type": "application/json"})
                        self.assertEqual(conn.getresponse().status, status)
            finally:
                server.shutdown()
                thread.join()
