"""Synthetic trials only. Never contact a provider or read the user's policy."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import board
import routing
from analytics import advisor, worker
from scoring import rankings
from test_scoring import timed


def matches():
    runs = []
    for n in range(3):
        for model in ("high", "medium"):
            events = [dict(kind="submitted", selected_model="Gemini Neon ("+model+")"),
                      dict(kind="accepted")]
            runs.append(dict(task="private-"+str(n), run=model, work="check", events=events,
                             assessment=dict(category="secret", scores={"high":91, "medium":80}),
                             route=dict(stage="review"),
                             resolution=dict(capability="files", observed="gemini-4-neon-"+model)))
    return runs


class AdvisorTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "board.db"
        self.db = board.connect(self.path)
        self.addCleanup(self.db.close)
        self.best = "agy/gemini-4-neon-high"
        self.current = "agy/gemini-4-neon-medium"
        self.state = dict(evidence="current", models=dict(
            routes={"review":self.current}, version=1, options={"review":[self.best, self.current]}),
            timeouts=dict(version=2, profiles=dict(review=dict(idle=5, limit=10, grace=0))))
        self.rows = matches()
        self.refresh()

    def refresh(self):
        self.analysis = dict(stale=False, revision=0,
                             report=dict(worker.metrics(self.rows, []), algorithmVersion=worker.REPORT_VERSION))
        opt = advisor.advice(self.db, self.state, self.analysis)
        self.state["optimization"] = opt
        return opt

    def test_display_only_unsupported_capability_roles_ties_and_stage(self):
        for key, value in (("capability", "text"), ("observed", None)):
            rows = matches()
            for r in rows[::2]:
                r["resolution"][key] = value
            self.assertFalse(worker.metrics(rows, [])["suggestions"])
        for mode in ("review", "stage", "tie", "role"):
            rows = matches()
            for r in (rows if mode == "tie" else rows[::2]):
                if mode == "review":
                    r["reviews"] = "some-run"
                elif mode == "stage":
                    r["route"] = {}
                elif mode == "role":
                    r["role"] = "architect"
                else:
                    r["assessment"]["scores"]["high"] = 80
            self.assertFalse(worker.metrics(rows, [])["suggestions"])
            self.assertTrue(all(r["eligible"] for r in rankings(rows)))

    def test_current_draft_requires_policy_and_version_and_evidence(self):
        opt = self.state["optimization"]
        change, = opt["drafts"]
        self.assertEqual((change["old"], change["value"]), (self.current, self.best))
        body = dict(key=opt["key"], change=change)
        def apply(data):
            return advisor.apply_draft(self.db, self.state, self.analysis, self.path, data)
        with patch.object(routing, "save", create=True) as save:
            for data in (None, {}, dict(body, key="old"), dict(body, change=dict(change,stage="design"))):
                with self.assertRaises(RuntimeError):
                    apply(data)
            self.state["models"]["version"] = 2
            with self.assertRaises(RuntimeError):
                apply(body)
            self.state["models"]["version"] = 1
            self.state["models"]["options"]["review"] = []
            with self.assertRaises(RuntimeError):
                apply(body)
            self.state["models"]["options"]["review"].append(self.best)
            save.assert_not_called()
            self.assertTrue(apply(body)["saved"])
            self.assertEqual(save.call_args.args[-1], {"review":self.best})
            board.append(self.db, ("new","work","x"), "start")
            with self.assertRaises(RuntimeError):
                apply(body)
            save.assert_called_once()

    def test_diagnose_anonymous_and_rejects_out_of_scope(self):
        frame = dict(strategy=self.state, analysis=self.analysis, runs=self.rows)
        model = "qwen3.8-flash"
        data = advisor.packet(self.analysis, self.state["optimization"]["drafts"], model)
        self.assertNotIn("private", json.dumps(data))
        self.assertNotIn("secret", json.dumps(data))
        self.assertFalse(advisor.packet(self.analysis, [], model)["allowed"])
        with patch.object(advisor, "explain", return_value=dict(reason="修改", routes={"design":self.best})):
            with self.assertRaises(ValueError):
                advisor.diagnose(self.db, model, lambda:frame)
        self.assertFalse(self.refresh()["history"])
        msg = json.dumps(dict(reason="复查", routes={"review":self.best}))
        output = json.dumps(dict(event="result", status="SUCCESS", response=msg))
        with patch.object(advisor.subprocess, "run", return_value=Mock(returncode=0, stdout=output)) as call:
            advisor.diagnose(self.db, model, lambda:frame)
            self.assertNotIn("secret", call.call_args.kwargs["input"])
            self.assertIn("--engine", call.call_args.args[0])
        self.assertFalse(self.refresh()["history"][0]["stale"])
        self.state["timeouts"]["version"] += 1
        self.assertTrue(self.refresh()["history"][0]["stale"])
        self.assertEqual(board.history(self.db), [])

    def test_timeout_groups_mixed_manual_and_version_impact(self):
        self.rows = [timed("a","idle"), timed("b","idle"), timed("c",stage="design")]
        self.assertFalse(self.refresh()["drafts"])
        self.rows[-1] = timed("c", extra_seconds=300)
        self.assertFalse(self.refresh()["drafts"])
        self.rows[-1] = timed("c")
        draft, = self.refresh()["drafts"]
        self.assertEqual((draft["old"], draft["value"]), (5,7))
        self.assertIn("architecture", draft["stages"])
        self.state["timeouts"]["profiles"]["review"]["limit"] = 12
        self.assertFalse(self.refresh()["drafts"])
        self.rows += [timed("a", version=1), timed("b",version=1)]
        def effect():
            self.refresh()
            return self.analysis["report"]["timeoutGroups"][0].get("impact")
        self.assertIsNone(effect()["delta"])
        self.rows.append(timed("c",version=1))
        self.assertEqual(effect()["delta"], 66.7)
        self.rows.append(timed("d", version=1, idle_seconds=200))
        self.assertIsNone(effect())

    def test_legacy_snapshot_projection_keeps_all_28_reports(self):
        for n in range(28):
            task = "legacy-" + str(n)
            # 78 real submissions in 27 tasks and 14 failures across the snapshot.
            deliveries = 0 if n == 0 else 2 if n <= 3 else 3
            scores = {}
            for i in range(deliveries + (n < 14)):
                run = task + "-" + str(i)
                key = task, "work", run
                scores[run] = 80
                if i < deliveries:
                    board.append(self.db, key, "submitted", selected_model="A" if n % 2 else "B")
                    board.review(self.db, run, "accepted")
                else:
                    board.append(self.db, key, "failed", selected_model="A")
            old = dict(category="test", version=1, score=77, scores=scores,
                       parts=dict(quality=80, speed=90, rework=75), rework_runs=[])
            with self.db:
                self.db.execute("INSERT INTO assessments SELECT ?,MAX(seq),? FROM events WHERE task=?",
                                (task, json.dumps(old), task))
        raw = list(self.db.execute("SELECT * FROM assessments"))
        runs = board.history(self.db)
        self.assertEqual(len(runs), 92)
        reports = [r["assessment"] for r in runs if "assessment" in r]
        self.assertEqual(len(reports), 28)
        self.assertEqual(sum(len(r["scores"]) for r in reports), 78)
        self.assertEqual(sum(r["score"] is not None for r in reports), 27)
        self.assertTrue(all(r["originalScore"] == 77 for r in reports))
        worker.refresh(self.db, board.history)
        self.assertFalse(worker.latest(self.db)["report"]["suggestions"])
        self.assertEqual(raw, list(self.db.execute("SELECT * FROM assessments")))

    def test_takeover_after_independent_rejection_and_original_score(self):
        for work, run in (("patch","a"),("patch-cr","r")):
            board.append(self.db, ("t",work,run), "submitted")
        board.review(self.db, "r", "accepted")
        board.review(self.db, "a", "rejected")
        board.takeover(self.db, "a", "已接管")
        with self.db:
            self.db.execute("INSERT INTO code_reviews(author,reviewer,rev,verdict) VALUES('a','r','abc','blocked')")
        summary = board.evaluate(self.db, "t", dict(category="test", strategy="check", reason="ok",
            quality=70, speed=90, scores={"r":99,"a":42}, rework_runs=[]))
        runs = board.history(self.db)
        record = runs[0]["assessment"]
        self.assertEqual(record["scores"], {"r":99,"a":42})
        self.assertEqual(record["originalScore"], summary["score"])
        with self.db:
            self.db.execute("UPDATE code_reviews SET rev=NULL")
        record = board.history(self.db)[0]["assessment"]
        self.assertEqual(record["scores"], {"r":99})
        self.assertIn("接管", record["excluded"]["a"])
        self.assertEqual(summary, json.loads(self.db.execute("SELECT report FROM assessments").fetchone()[0]))
