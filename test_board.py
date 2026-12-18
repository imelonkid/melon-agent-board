import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import board


def payload(page):
    return json.loads(page.split('id="payload">', 1)[1].split('</script>', 1)[0])


class ObserverTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        self.db = board.connect(self.path)
        self.addCleanup(self.db.close)

    def feed(self, messages, code=0, path=None):
        script = self.path.with_suffix(".py")
        script.write_text("import sys\nprint(sys.stdin.read(),end='')\nsys.exit(%d)" % code)
        payload = "".join(json.dumps(m) + "\n" for m in messages)
        result = subprocess.run([sys.executable, board.__file__, "--db", str(path or self.path),
                                 "run", "sample", "work", str(script)],
                                input=payload, text=True, capture_output=True)
        self.assertEqual(result.stdout, payload)
        self.assertEqual(result.returncode, code)
        return result.stderr

    def test_lifecycle(self):
        marker = "PRIVATE_MARKER"
        self.feed([dict(event="init", cwd=marker, conversation_id=marker),
                   dict(event="step_update", tool="read_file", file=marker),
                   dict(event="step_update", tool=marker),
                   dict(event="result", outcome="待复核", status="SUCCESS", exit_code=0,
                        response=marker)])
        run, = board.history(self.db)
        self.assertEqual([e["kind"] for e in run["events"]], ["start","init","step","step","submitted"])
        self.assertNotIn(marker.encode(), self.path.read_bytes())
        board.review(self.db, run["run"], "accepted")
        with self.assertRaises(ValueError):
            board.review(self.db, run["run"], "rejected")

    def test_model_per_round(self):
        for name in ("Gemini Test (High)", None, "hidden/path"):
            self.feed([dict(event="init"), dict(event="result", status="SUCCESS",
                       outcome="待复核", exit_code=0, selected_model=name)])
        first, old, invalid = board.history(self.db)
        board.review(self.db, first["run"], "accepted")
        events = board.history(self.db)[0]["events"]
        self.assertEqual(events[-2]["selected_model"], "Gemini Test (High)")
        for event in (events[0], events[-1], old["events"][-1], invalid["events"][-1]):
            self.assertNotIn("selected_model", event)

    def test_late_review(self):
        for run in ("old", "new"):
            board.append(self.db, ("T", "A", run), "submitted")
        board.review(self.db, "old", "rejected")
        runs = board.history(self.db)
        self.assertEqual(runs[-1]["run"], "new")
        data = payload(board.page(runs))
        self.assertEqual(data["runs"][-1]["events"][-1]["kind"], "submitted")
        self.assertEqual(data["runs"][0]["events"][-1]["kind"], "rejected")

    def test_missing_result_and_failed_exit(self):
        self.feed([dict(event="init")])
        self.feed([dict(event="init"), dict(event="result", status="SUCCESS",
                                             outcome="待复核", exit_code=0)], 9)
        self.assertEqual([r["events"][-1]["kind"] for r in board.history(self.db)],
                         ["unknown", "failed"])

    def test_storage_failure(self):
        err = self.feed([dict(event="init")], 7, self.path.parent)
        self.assertIn("采集未启动", err)

    def test_grouping(self):
        for task in ("T", "U"):
            for work in ("A", "B"):
                board.append(self.db, (task, work, task + work), "start")
        runs = payload(board.page(board.history(self.db)))["runs"]
        self.assertEqual([(r["task"], r["work"]) for r in runs],
                         [("T", "A"), ("T", "B"), ("U", "A"), ("U", "B")])

    def test_canvas_snapshot(self):
        marker = "</script><script>alert(1)</script>"
        board.append(self.db, ("task", marker, "run"), "init")
        runs = board.history(self.db)
        snapshot = board.page(runs)
        self.assertNotIn(marker, snapshot)
        self.assertEqual(payload(snapshot), {"live": False, "runs": runs})
        self.assertEqual(payload(board.page(runs, live=True)), {"live": True, "runs": runs})
        self.assertNotIn("<script src=", snapshot)
        self.assertIn("vue v3.5.46", snapshot)
