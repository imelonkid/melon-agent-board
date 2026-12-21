import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import board
from analytics import worker
from delegation import decision


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "local.db"
        self.db = board.connect(self.path)
        self.addCleanup(self.db.close)

    def test_direct_work_background_refresh_without_fake_calls(self):
        decision.update(self.db, "solo", "plan", dict(base=0, goal="直做", choice="direct", reason="简短"))
        subprocess.run([sys.executable, board.__file__, "--db", str(self.path), "task", "close", "solo"],
                       text=True, input=json.dumps(dict(version=1, summary="完成", evidence="已校对")),
                       stdout=subprocess.DEVNULL, check=True)
        until = time.monotonic() + 8
        while worker.latest(self.db)["stale"] and time.monotonic() < until:
            time.sleep(.05)
        current = worker.latest(self.db)
        self.assertFalse(current["stale"])
        self.assertEqual(current["report"]["choices"], {"direct": 1})
        self.assertEqual(current["report"]["closed"], 1)
        self.assertEqual(board.history(self.db), [])
        page = board.page([], db=self.db)
        payload = json.loads(page.split('id="payload">', 1)[1].split('</script>', 1)[0])
        self.assertEqual(payload["documents"][0]["plan"]["goal"], "直做")
        self.assertEqual(payload["analysis"], current)

    def test_late_worker_cannot_publish_stale_inputs(self):
        def changed(*_):
            board.append(self.db, ("task","review","new"), "start")
            return {"old": True}
        with patch.object(worker, "metrics", changed):
            worker.refresh(self.db, board.history)
        self.assertTrue(worker.latest(self.db)["stale"])
        self.assertIsNone(worker.latest(self.db)["report"])
        worker.refresh(self.db, board.history)
        with patch.object(worker, "metrics", side_effect=AssertionError("重复计算")):
            worker.refresh(self.db, board.history)
        with self.db:
            self.db.execute("UPDATE events SET kind='failed'")
        self.assertTrue(worker.latest(self.db)["stale"])
        worker.refresh(self.db, board.history)
        with self.db:
            self.db.execute("DELETE FROM events")
        self.assertTrue(worker.latest(self.db)["stale"])

    def test_ranking_requires_independent_comparisons(self):
        runs = []
        for i in range(3):
            for model in ("A","B"):
                runs.append(dict(task=str(i), engine="Codex", run=model, route={"stage":"review"},
                                 assessment=dict(category="test", scores={"A":91, "B":80}),
                                 events=[dict(kind="accepted", selected_model=model)]))
        self.assertFalse(worker.metrics(runs[:-1] + [runs[1]], [])["suggestions"])
        suggestion, = worker.metrics(runs, [])["suggestions"]
        self.assertEqual(suggestion["candidate"]["model"], "A")
        self.assertEqual(suggestion["comparison"]["samples"], 3)
        for run in runs[::2]:
            run["route"]["stage"] = "implement"
        self.assertFalse(worker.metrics(runs, [])["suggestions"])
        for run in runs:
            del run["route"]
        self.assertFalse(worker.metrics(runs, [])["suggestions"])

    def test_reassessment_invalidates_report_without_new_run(self):
        key = "docs", "text", "r"
        board.append(self.db, key, "submitted", selected_model="A")
        board.review(self.db, "r", "accepted")
        report = dict(category="review", strategy="solo", reason="ok", quality=90, speed=90,
                      rework_runs=[], scores={"r":80})
        board.evaluate(self.db, "docs", report)
        before = board.history(self.db)
        worker.refresh(self.db, board.history)
        self.assertEqual(board.history(self.db), before)
        board.evaluate(self.db, "docs", dict(report, scores={"r":70}))
        self.assertTrue(worker.latest(self.db)["stale"])
        worker.refresh(self.db, board.history)
        self.assertEqual(worker.latest(self.db)["report"]["models"][0]["score"],70)
