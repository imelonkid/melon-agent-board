"""No external executors. Verify task documents against the real Board event stream."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board
from delegation import decision


def plan(base=0):
    return dict(base=base, goal="迁移入口", choice="hybrid", reason="可独立验收",
                criteria={"a": "测试通过", "b": "界面通过"},
                works={"cli": dict(owner="Codex", criteria=["a"], deps={"schema": "V1"}),
                       "ui": dict(owner="agy", criteria=["b"])})


def report(version=1, **fields):
    return dict(version=version, summary="已检查", evidence="通过两项", **fields)


class TaskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "board.db"
        self.db = board.connect(self.path)
        self.addCleanup(self.db.close)

    def update(self, action, data, work=None):
        decision.update(self.db, "task", action, data, work)

    def doc(self):
        return decision.view(self.db, "task")

    def test_direct_task_has_no_runs_and_cannot_spawn(self):
        self.update("plan", dict(base=0, goal="改文案", choice="direct", reason="范围简单"))
        with patch("board.subprocess.Popen") as spawn, self.assertRaises(ValueError):
            board.capture(self.path, "task", "cli", ["do-not-spawn"])
        spawn.assert_not_called()
        self.update("close", report())
        self.assertEqual(decision.summary(self.db), [
            dict(task="task", mode="direct", closed=True, revision=1)])
        self.assertTrue(self.doc()["closed"])
        self.assertFalse(board.history(self.db))
        with self.assertRaises(ValueError):
            self.update("plan", plan(1))

    def test_blocked_or_missing_work_rolls_back_start(self):
        self.update("plan", dict(base=0, goal="不可外发", choice="blocked", reason="未获授权"))
        with self.assertRaises(ValueError):
            board.append(self.db, ("task", "ui", "r1"), "start")
        with self.assertRaises(ValueError):
            self.update("close", report())
        self.update("plan", plan(1))
        with self.assertRaises(ValueError):
            board.append(self.db, ("task", "unplanned", "r2"), "start")
        self.assertFalse(board.history(self.db))
        self.assertEqual(len(self.doc()["decisions"]), 2)

    def test_review_requires_matching_author_and_unchanged_inputs(self):
        self.update("plan", plan())
        board.append(self.db, ("task", "cli", "author"), "start")
        audit = dict(author="author")
        with self.assertRaises(ValueError):
            board.append(self.db, ("task", "cli-cr", "spoof"), "start")
        with self.assertRaises(ValueError):
            board.append(self.db, ("task", "ui-cr", "spoof"), "start", internal=audit)
        board.append(self.db, ("task", "cli-cr", "review"), "start", internal=audit)
        self.assertEqual(self.doc()["runs"][-1]["author"], "author")
        changed = plan(1)
        changed["works"]["cli"]["deps"]["schema"] = "V2"
        self.update("plan", changed)
        with self.assertRaises(ValueError):
            board.append(self.db, ("task", "cli-cr", "late"), "start", internal=audit)

    def test_unrelated_change_does_not_invalidate_parallel_handoff(self):
        self.update("plan", plan())
        changed = plan(1)
        changed["criteria"]["b"] = "需验证暗色模式"
        self.update("plan", changed)
        self.update("handoff", report(source="native"), "cli")
        self.update("handoff", report(), "ui")
        self.assertEqual([h["stale"] for h in self.doc()["handoffs"]], [False, True])
        with self.assertRaises(ValueError):
            self.update("close", report(2))
        self.update("handoff", report(2), "ui")
        self.update("close", report(2))
        self.assertTrue(self.doc()["closed"])

    def test_run_binding_no_relabel_or_duplicate_or_revival(self):
        self.update("plan", plan())
        for kind in ("start", "submitted"):
            board.append(self.db, ("task", "cli", "r1"), kind)
        changed = plan(1)
        changed["works"]["cli"]["deps"]["schema"] = "V2"
        self.update("plan", changed)
        self.update("plan", plan(2))
        initial = board.history(self.db)
        for record, work in ((report(run="r1"), "ui"), (report(3, run="r1"), "cli"),
                             (report(run="r1", source="historical"), "cli")):
            with self.assertRaises(ValueError):
                self.update("handoff", record, work)
        self.update("handoff", report(run="r1"), "cli")
        self.assertTrue(self.doc()["handoffs"][0]["stale"])
        with self.assertRaises(ValueError):
            self.update("handoff", report(run="r1"), "cli")
        self.assertEqual(board.history(self.db), initial)

    def test_new_run_requires_its_own_handoff_and_review(self):
        self.update("plan", plan())
        self.update("handoff", report(source="native"), "ui")
        self.update("handoff", report(), "cli")
        for run in ("first", "retry"):
            key = "task", "cli", run
            board.append(self.db, key, "start")
            board.append(self.db, key, "submitted")
            self.update("handoff", report(run=run), "cli")
            self.assertEqual(self.doc()["missing"], ["cli"])
            with self.assertRaises(ValueError):
                self.update("close", report())
            board.review(self.db, run, "accepted")
            self.assertEqual(self.doc()["missing"], [])
        self.assertEqual([h["stale"] for h in self.doc()["handoffs"]], [False, True, True, False])
        self.update("close", report())

    def test_old_review_cannot_block_updated_scope(self):
        self.update("plan", plan())
        board.append(self.db, ("task", "cli", "old"), "start")
        board.append(self.db, ("task", "cli", "old"), "submitted")
        self.update("plan", dict(base=1, choice="direct", goal="主控收尾", reason="范围变更"))
        self.update("close", report(2))
        self.assertTrue(self.doc()["runs"][0]["stale"])
        self.assertTrue(self.doc()["closed"])

    def test_unchanged_scope_still_waits_for_prior_run(self):
        self.update("plan", plan())
        board.append(self.db, ("task", "ui", "pending"), "start")
        key = "task", "ui", "retry"
        for kind in ("start", "submitted", "accepted"):
            board.append(self.db, key, kind)
        self.update("handoff", report(run="retry"), "ui")
        self.update("handoff", report(), "cli")
        with self.assertRaises(ValueError):
            self.update("close", report())
        board.append(self.db, ("task", "ui", "pending"), "failed")
        self.update("close", report())

    def test_failed_run_cannot_complete_work_without_takeover(self):
        self.update("plan", plan())
        self.update("handoff", report(), "ui")
        for result in ("failed", "rejected", "unknown"):
            board.append(self.db, ("task", "cli", result), "start")
            board.append(self.db, ("task", "cli", result), result)
            self.update("handoff", report(run=result), "cli")
            with self.assertRaises(ValueError):
                self.update("close", report())
        self.update("handoff", report(source="lead"), "cli")
        self.update("close", report())

    def test_risk_or_policy_change_requires_new_evidence(self):
        self.update("plan", plan())
        self.update("handoff", report(), "ui")
        self.update("plan", dict(plan(1), risk="高"))
        self.update("handoff", report(2), "cli")
        self.update("plan", dict(plan(2), risk="高", policy="v2"))
        self.assertTrue(all(h["stale"] for h in self.doc()["handoffs"]))

    def test_legacy_run_is_explicit_evidence_only(self):
        board.append(self.db, ("task", "ui", "legacy"), "start")
        board.append(self.db, ("task", "ui", "legacy"), "failed")
        self.update("plan", plan())
        with self.assertRaises(ValueError):
            self.update("handoff", report(run="legacy"), "ui")
        self.update("handoff", report(run="legacy", source="historical"), "ui")
        self.assertEqual(self.doc()["handoffs"][0]["source"], "historical")
        self.assertFalse(self.doc()["runs"])
        self.update("handoff", report(), "cli")
        with self.assertRaises(ValueError):
            self.update("close", report())

    def test_validate_and_reject_stale_base(self):
        for edit in (dict(base=True), dict(choice="direct"), dict(goal="line\nbreak"),
                     dict(prompt="raw input"), dict(criteria={}), dict(works={"ui": "no criteria"})):
            with self.assertRaises(ValueError):
                self.update("plan", {**plan(), **edit})
        self.update("plan", plan())
        with self.assertRaises(ValueError):
            self.update("plan", plan())
        self.assertEqual(self.doc()["revision"], 1)

    def test_new_manual_delegation_requires_explicit_choice(self):
        proc = subprocess.run([sys.executable, board.__file__, "--db", str(self.path),
                               "task", "plan", "task"], input=json.dumps(plan()),
                              text=True, capture_output=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--manual-reason", proc.stderr)
        self.assertEqual(decision.summary(self.db), [])

    def test_empty_first_plan_does_not_skip_manual_reason(self):
        self.update("plan", dict(base=0, goal="试验", choice="direct", reason="主控执行"))
        with self.assertRaisesRegex(ValueError, "manual-reason"):
            decision.update(self.db, "task", "plan", plan(1), manual_reason="")
        self.assertEqual(self.doc()["revision"], 1)

    def test_native_metadata_is_scoped_and_optional(self):
        self.update("plan", plan())
        for source, payload in [("lead", {"engine": "x"}), ("native", {"tokens": 1}),
                                ("native", {"model": ""}), ("native", [])]:
            with self.assertRaises(ValueError):
                self.update("handoff", report(source=source, execution=payload), "cli")
        self.update("handoff", report(source="native"), "cli")
        self.assertNotIn("execution", self.doc()["handoffs"][0])
        self.assertEqual(self.doc()["runs"], [])

    def test_real_cli_only_shares_selected_context(self):
        def cli(*args, data=None):
            proc = subprocess.run([sys.executable, board.__file__, "--db", str(self.path), "task", *args],
                                  text=True, capture_output=True, input=json.dumps(data))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)
        cli("plan", "task", "--manual-reason", "手工演示", data=plan())
        scope = cli("input", "task", "cli")
        self.assertEqual(scope["criteria"], {"a": "测试通过"})
        self.assertNotIn("agy", json.dumps(scope))
        cli("handoff", "task", "cli", data=report())
        self.assertEqual(cli("show", "task")["handoffs"][0]["work"], "cli")
