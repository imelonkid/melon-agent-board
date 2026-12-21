"""Local policy UI, dispatch binding, and evidence. No API calls or account discovery."""
from contextlib import closing
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import board
import routing
from delegation.policy import timeout_policy


class PolicyIntegration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sample.db"
        self.policy = board.policy_path(self.path)
        self.db = board.connect(self.path)
        self.addCleanup(self.db.close)
        self.server = board.ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
        self.server.path = self.path
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.host = "127.0.0.1:%s" % self.server.server_port
        catalog = patch.dict(routing.CATALOG, claude=["qwen3.8-flash"], agy=["gemini-4-neon-medium"])
        catalog.start()
        self.addCleanup(catalog.stop)

    def post(self, endpoint, payload, *, origin=None, status=200):
        headers = {"Origin": origin or "http://"+self.host, "X-Board-Action": "1",
                   "Content-Type": "application/json"}
        with closing(http.client.HTTPConnection(self.host, timeout=3)) as client:
            client.request("POST", endpoint, body=json.dumps(payload), headers=headers)
            response = client.getresponse()
            self.assertEqual(response.status, status)
            if status != 403:
                return json.load(response)

    def test_local_policy_boundary_and_effective_version(self):
        before = board.dashboard(self.db, [])["strategy"]
        profiles = before["timeouts"]["profiles"]
        profiles["review"]["idle"] = 6
        data = dict(version=0, profiles=profiles)
        self.post("/policy", data, origin="https://example.invalid", status=403)
        self.post("/invalid", data, status=403)
        self.post("/policy", dict(data, version=True), status=400)
        self.assertFalse(self.policy.exists())
        self.assertEqual(self.post("/policy", data)["version"], 1)
        self.post("/policy", data, status=409)
        with patch.dict("os.environ", MELON_BOARD_POLICY=str(self.policy)):
            self.assertEqual(timeout_policy("review"), (1, 360, 600, 120))
        changed = board.dashboard(self.db, [])["strategy"]
        self.assertEqual(changed["idle"]["review"], 360)
        self.assertNotEqual(before["version"], changed["version"])
        self.assertEqual(self.post("/policy", dict(version=1, rollback=0))["version"], 2)
        restored = board.dashboard(self.db, [])["strategy"]
        self.assertEqual(before["idle"], restored["idle"])
        self.assertNotEqual(before["version"], restored["version"])

    def test_model_setting_freezes_preflight_and_invalidates_snapshot(self):
        before = board.dashboard(self.db, [])["strategy"]
        values = dict(before["models"]["routes"], review="claude/qwen3.8-flash")
        data = dict(version=0, routes=values)
        self.assertEqual(self.post("/routes", data)["version"], 1)
        self.post("/routes", data, status=409)
        current = board.dashboard(self.db, [])["strategy"]
        self.assertNotEqual(current["version"], before["version"])
        self.assertEqual(current["defaults"]["review"], values["review"])
        command = ["python", str(routing.delegate_script()), "--cwd", ".", "--stage", "review"]
        frozen, selected = routing.preflight(command, self.policy)
        self.assertEqual(selected["reason"], "阶段配置")
        self.assertEqual(selected["version"], 1)
        self.assertEqual(selected["model"], "qwen3.8-flash")
        for extra in (["--conversation", "session"], ["--engine", "agy"]):
            _, overridden = routing.preflight(command + extra, self.policy)
            self.assertEqual(overridden["engine"], "agy")
            self.assertEqual(overridden["model"], "gemini-4-neon-high")
        with self.assertRaisesRegex(SystemExit, "2"):
            routing.preflight(command + ["--require-read", "README.md"], self.policy)
        self.post("/routes", dict(version=1, routes=before["models"]["routes"]))
        self.assertEqual(routing.preflight(frozen, self.policy)[1]["model"], "qwen3.8-flash")
        self.assertEqual(routing.preflight(command, self.policy)[1]["engine"], "agy")

    def test_confirm_current_draft_once_and_invalidate_on_new_route_evidence(self):
        policy = dict(mode="dynamic", version=0, profile="review", idle_seconds=300,
                      max_seconds=600, deadline_seconds=300, grace_seconds=120)
        for index in range(3):
            task = "trial" + str(index)
            key = (task, "audit", task)
            board.append(self.db, key, "start")
            with self.db:
                self.db.execute("INSERT INTO run_routes VALUES(?,?,?,?)", (task, "review", None, None))
            if index < 2:
                board.append(self.db, key, "failed", timeout=dict(policy, reason="idle"))
            else:
                board.append(self.db, key, "submitted", timeout=policy)

        def current():
            board.worker.refresh(self.db, board.history)
            opt = board.dashboard(self.db, board.history(self.db))["strategy"]["optimization"]
            return dict(key=opt["key"], change=opt["drafts"][0])

        previous = current()
        self.assertEqual(previous["change"]["value"], 7)
        with self.db:
            self.db.execute("INSERT INTO run_resolutions VALUES('trial0',?)", (json.dumps({"capability":"files"}),))
        self.assertTrue(board.worker.latest(self.db)["stale"])
        self.post("/apply-draft", previous, status=409)
        body = current()
        self.post("/apply-draft", previous, status=409)
        self.post("/apply-draft", body, origin="https://example.invalid", status=403)
        self.assertTrue(self.post("/apply-draft", body)["saved"])
        self.post("/apply-draft", body, status=409)
        state = board.dashboard(self.db, board.history(self.db))["strategy"]
        self.assertEqual(state["timeouts"]["version"], 1)
        self.assertEqual(state["timeouts"]["profiles"]["review"]["idle"], 7)
        self.assertEqual(state["optimization"]["drafts"], [])
