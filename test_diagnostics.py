import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import board
from delegation import decision


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"
        self.db = board.connect(self.path)
        self.addCleanup(self.db.close)

    def collect(self, *events):
        script = self.path.with_suffix(".py")
        script.write_text("import sys; print(sys.stdin.read(), end='')")
        result = subprocess.run([sys.executable, board.__file__, "--db", self.path,
                                 "run", "task", "work", script], text=True,
                                input="".join(json.dumps(e) + "\n" for e in events), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)  # legacy passthrough
        return board.history(self.db)[-1]

    def test_no_init_keeps_actual_engine_and_safe_error(self):
        run = self.collect(dict(event="error", engine="claude", failure_code="auth", message="PRIVATE"))
        self.assertEqual(run["engine"], "Claude Code")
        self.assertEqual(run["events"][-1]["failure"]["code"], "auth")
        self.assertNotIn(b"PRIVATE", self.path.read_bytes())

    def test_phase_bounds_and_conflict(self):
        timeout = dict(idle_seconds=10, max_seconds=20, deadline_seconds=12, mode="dynamic")
        events = self.collect(dict(event="init", phase="PRIVATE", timeout=timeout),
                              dict(event="step_update", phase="reading", tool="read_file"),
                              dict(event="step_update", phase="waiting"),
                              dict(event="error", failure_code=["PRIVATE"]),
                              dict(event="result", status="SUCCESS"))["events"]
        self.assertEqual([e.get("phase") for e in events[:-1]], ["starting", "waiting", "reading", "waiting"])
        self.assertEqual(events[-1]["failure"]["code"], "protocol")
        self.assertEqual(events[-1]["timeout"], timeout)
        self.assertNotIn(b"PRIVATE", self.path.read_bytes())

    def test_legacy_annotation_preserves_reason_and_invalidates_report(self):
        board.append(self.db, ("t", "w", "a"), "failed", reason="执行未成功")
        board.worker.refresh(self.db, board.history)
        self.assertEqual(board.history(self.db)[0]["events"][0]["failure"]["code"], "unknown")
        board.classify(self.db, "a", "protocol", "已复现旧协议不兼容")
        self.assertTrue(board.worker.latest(self.db)["stale"])
        event = board.history(self.db)[0]["events"][0]
        self.assertEqual(event["reason"], "执行未成功")
        self.assertEqual(event["failure"]["origin"], "lead")
        self.assertEqual(event["failure"]["code"], "protocol")
        self.assertIn("at", event["failure"])
        with self.assertRaises(ValueError):
            board.classify(self.db, "a", "execution", "不能覆盖")

    def test_timeout_and_retry_do_not_rewrite_history(self):
        policy = dict(idle_seconds=230, deadline_seconds=230, max_seconds=230, reason="limit")
        board.append(self.db, ("t", "w", "a"), "failed", timeout=policy)
        with self.assertRaises(ValueError):
            board.classify(self.db, "a", "protocol", "冲突")
        board.append(self.db, ("t", "w", "b"), "start")
        board.append(self.db, ("t", "w", "c"), "start")
        board.append(self.db, ("t", "w", "b"), "failed")
        board.append(self.db, ("t", "w", "d"), "start")
        a, b, c, d = board.history(self.db)
        self.assertEqual(a["events"][0]["failure"]["code"], "timeout_limit")
        self.assertEqual(b["retryOf"], "a")
        self.assertNotIn("retryOf", c)
        self.assertNotIn("retryOf", d)

    def test_new_plan_is_not_a_retry(self):
        plan = dict(base=0, goal="初次核对", reason="独立验证", choice="delegate",
                    criteria={"check": "核对结论"}, works={"w": dict(owner="Codex", criteria=["check"])})
        decision.update(self.db, "t", "plan", plan)
        board.append(self.db, ("t", "w", "a"), "start")
        board.append(self.db, ("t", "w", "a"), "failed")
        decision.update(self.db, "t", "plan", dict(plan, base=1, goal="新的目标"))
        board.append(self.db, ("t", "w", "b"), "start")
        self.assertNotIn("retryOf", board.history(self.db)[1])
