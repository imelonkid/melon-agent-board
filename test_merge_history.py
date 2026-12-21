"""Only synthetic databases, including a duplicated and annotated pilot."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import board
from delegation import decision
from merge_history import merge


class HistoryMergeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.old = self.root / "old.db"
        self.pilot = self.root / "pilot #1.db"
        self.copy = self.root / "copy.db"
        self.out = self.root / "new" / "events.db"
        with closing(board.connect(self.old)) as db:
            board.append(db, ("old", "ui", "one"), "start")
            board.append(db, ("old", "ui", "one"), "failed")
            db.executescript("""
                INSERT INTO run_controls VALUES('one', 300, 1);
                DROP TABLE event_diagnostics;
                DROP TABLE task_decisions;
            """)
        with closing(board.connect(self.pilot)) as db:
            decision.update(db, "direct", "plan", dict(base=0, choice="direct", goal="文章", reason="简单"))
            decision.update(db, "new", "plan", dict(base=0, choice="hybrid", goal="审核", reason="复核",
                            criteria={"a": "复核"}, works={"ui": {"owner": "agy", "criteria": ["a"]}}))
            key = ("new", "ui", "two")
            board.append(db, key, "start", selected_model="model", project="demo")
            board.append(db, key, "submitted", usage={"total_tokens": 42})
            board.append(db, key, "accepted")
            report = dict(version=1, summary="交接", evidence="验收通过")
            decision.update(db, "new", "handoff", dict(report, run="two"), "ui")
            decision.update(db, "new", "close", report)
            board.evaluate(db, "new", dict(quality=80, speed=90, scores={"two": 90},
                           category="开发", strategy="委派", reason="成功", rework_runs=[]))
            with closing(sqlite3.connect(self.copy)) as clone:
                db.backup(clone)
                clone.executescript("""
                    INSERT INTO event_diagnostics(seq,origin,memo) VALUES(3,'lead','补注');
                    UPDATE analysis_state SET completed=revision,report='bad-cache';
                """)
        self.sources = [("old", self.old), ("pilot", self.pilot), ("extra", self.copy)]

    def test_new_database_preserves_data_and_references(self):
        before = [p.read_bytes() for _, p in self.sources]
        stats = merge(self.sources * 2, self.out)
        self.assertEqual(before, [p.read_bytes() for _, p in self.sources])
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertEqual(stats["total"]["tasks"], 3)
        self.assertEqual(stats["total"]["runs"], 2)
        self.assertEqual(stats["total"]["events"], 5)
        self.assertEqual(stats["sources"][2]["added"], {"event_diagnostics": 1})
        for source in stats["sources"][3:]:
            self.assertEqual(source["new_events"], 0)
            self.assertEqual(source["added"], {})
        with closing(board.connect(self.out)) as db:
            self.assertEqual(db.execute("SELECT * FROM run_controls").fetchall(), [])
            self.assertEqual(db.execute("SELECT * FROM archived_controls").fetchall(), [("one", 300, 1)])
            self.assertEqual(db.execute("SELECT seq,memo FROM event_diagnostics").fetchall(), [(5, "补注")])
            self.assertEqual(db.execute("SELECT source FROM history_origins WHERE task='new' ORDER BY source")
                             .fetchall(), [("extra",), ("pilot",)])
            second = board.history(db)[1]
            self.assertEqual(second["assessment"]["scores"], {"two": 90})
            self.assertEqual(second["events"][0]["selected_model"], "model")
            self.assertEqual(second["events"][1]["usage"], {"total_tokens": 42})
            doc = decision.view(db, "new")
            self.assertTrue(doc["closed"])
            self.assertEqual(doc["handoffs"][0]["status"], "accepted")
            self.assertFalse(board.worker.latest(db)["stale"])
        self.assertEqual(merge([("restored", self.out)])["total"], stats["total"])

    def test_preserve_duplicate_native_handoffs_and_distinct_event_positions(self):
        with closing(board.connect(self.pilot)) as db:
            db.executescript("""
                INSERT INTO task_handoffs(task,work,revision,report,at)
                SELECT 'new','ui',1,'{"source":"native","version":1}','instant' FROM events LIMIT 2;
                UPDATE events SET seq=seq+10;
                UPDATE model_choices SET seq=seq+10;
                UPDATE usage_counts SET seq=seq+10;
                UPDATE assessments SET through_seq=through_seq+10;
            """)
        stats = merge(self.sources * 2)
        self.assertEqual(stats["total"]["task_handoffs"], 3)
        self.assertEqual(stats["total"]["annotations"], 1)

    def test_incompatible_history_does_not_publish_partial_result(self):
        for sql, error in [
            ("UPDATE events SET tool='other' WHERE seq=1", "events"),
            ("UPDATE events SET task='other'", "events"),
            ("UPDATE model_choices SET label='wrong'", "model_choices"),
            ("UPDATE event_diagnostics SET seq=99", "event_diagnostics"),
            ("CREATE TABLE lost(id INTEGER)", "lost")
        ]:
            with self.subTest(sql=sql):
                altered = self.root / "altered.db"
                with closing(sqlite3.connect(self.copy)) as source, closing(sqlite3.connect(altered)) as copy:
                    source.backup(copy)
                    copy.executescript(sql)
                with self.assertRaisesRegex(ValueError, error):
                    merge(self.sources[:2] + [("changed", altered)], self.out)
                self.assertFalse(self.out.exists())

    def test_orphan_decision_link_and_name_collision(self):
        with closing(board.connect(self.pilot)) as db:
            db.executescript("UPDATE task_run_links SET revision=3")
        with self.assertRaisesRegex(ValueError, "task_run_links"):
            merge(self.sources[:2], self.out)
        with self.assertRaisesRegex(ValueError, "来源简称重复"):
            merge([("a", self.old), ("a", self.copy)], self.out)
        self.assertFalse(self.out.exists())

    def test_snapshot_contains_committed_wal_data(self):
        with closing(board.connect(self.pilot)) as db:
            db.executescript("PRAGMA journal_mode=WAL; INSERT INTO task_titles VALUES('new','待核对');")
            db.execute("UPDATE task_titles SET title='未提交'")
            merge([("live", self.pilot)], self.out)
            with closing(sqlite3.connect(self.out)) as snapshot:
                self.assertEqual(snapshot.execute("SELECT title FROM task_titles").fetchone()[0], "待核对")

    def test_handoff_report_cannot_link_another_version(self):
        with closing(board.connect(self.pilot)) as db:
            data = json.loads(db.execute("SELECT report FROM task_handoffs").fetchone()[0])
            data["version"] = 2
            db.execute("UPDATE task_handoffs SET report=?", (json.dumps(data),))
            db.commit()
        with self.assertRaisesRegex(ValueError, "交接版本冲突"):
            merge(self.sources[:2], self.out)
        self.assertFalse(self.out.exists())

    def test_read_only_cli_and_existing_output(self):
        cli = [sys.executable, str(Path(__file__).with_name("merge_history.py"))]
        result = subprocess.run(cli + ["--source", f"test={self.pilot}"], capture_output=True, check=True)
        self.assertFalse(json.loads(result.stdout)["written"])
        self.assertFalse(self.out.exists())
        missing = self.root / "missing.db"
        result = subprocess.run(cli + ["--source", f"missing={missing}"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(missing.exists())
        before = self.old.read_bytes()
        with self.assertRaisesRegex(ValueError, "已存在"):
            merge(self.sources, self.old)
        self.assertEqual(self.old.read_bytes(), before)
