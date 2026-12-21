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

    def test_control_requests(self):
        key = ("task", "work", "a"*32)
        timer = dict(profile="review", controllable=True, extra_seconds=0, max_seconds=600)
        request = dict(run=key[2], minutes=5, extra=0)
        board.append(self.db, key, "init", timeout=timer)
        self.assertTrue(board.control(self.db, request)["pending"])
        with self.assertRaises(RuntimeError):
            board.control(self.db, request)
        with self.assertRaises(ValueError):
            board.control(self.db, dict(request, minutes=55))
        board.control(self.db, dict(request, minutes=0))
        self.assertEqual(self.db.execute("SELECT stop FROM run_controls").fetchone(), (1,))
        board.append(self.db, key, "failed")
        with self.assertRaises(RuntimeError):
            board.control(self.db, request)

    def test_dynamic_timeout_events(self):
        policy = dict(idle_seconds=300, max_seconds=600, deadline_seconds=300)
        self.feed([dict(event="init", timeout=dict(policy, secret="private-field")),
                   dict(event="step_update", timeout=dict(policy, deadline_seconds=420)),
                   dict(event="result", status="ERROR", timeout=dict(policy, deadline_seconds=420, reason="idle"))], 1)
        events = board.history(self.db)[0]["events"]
        self.assertEqual(events[1]["timeout"], policy)
        self.assertEqual(events[2]["timeout"]["deadline_seconds"], 420)
        self.assertIn("无有效进展", events[3]["reason"])
        self.assertNotIn("private-field", board.page(board.history(self.db)))
        self.assertIsNone(board.timeout_policy(dict(policy, deadline_seconds=601)))
        self.assertIsNone(board.timeout_policy(dict(policy, idle_seconds=True)))
        self.assertIsNone(board.timeout_policy(None))

    def test_run_reasons(self):
        self.feed([dict(event="result", problems=["步骤失败 read_file"] * 4 + ["缺少读取记录 PRIVATE_MARKER"])], 1)
        self.feed([dict(event="init"), dict(event="result", status="SUCCESS", outcome="待复核", exit_code=0)])
        first, second = board.history(self.db)
        self.assertEqual(first["events"][-1]["reason"], "文件读取失败 4 次，未完成指定文件读取")
        self.assertNotIn(b"PRIVATE_MARKER", self.path.read_bytes())
        board.review(self.db, second["run"], "rejected", "未落地即可互动")
        board.append(self.db, ("sample", "work", "old"), "failed")
        board.explain(self.db, "old", "缺少必读文件")
        with self.assertRaises(ValueError):
            board.explain(self.db, "old", "覆盖")
        events = [r["events"][-1] for r in board.history(self.db)]
        self.assertEqual(events[1]["reason"], "未落地即可互动")
        self.assertEqual(events[2]["reason"], "缺少必读文件")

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

    def test_policy_evidence(self):
        root = self.path.parent
        runs = [dict(task="A")]
        self.assertEqual(len(board.strategy(self.db, runs, root)["missing"]), 2)
        skill = root / "SKILL.md"
        skill.write_text("只读默认用 `plan`。 private-text")
        (root / "scripts").mkdir()
        (root / "scripts/delegate.py").write_text('parser.add_argument("--timeout", type=int, default=90)')
        first = board.strategy(self.db, runs, root)
        self.assertEqual(first["timeout"], 90)
        self.assertNotIn("private-text", str(first))
        self.assertEqual(first["rules"][0]["name"], "只读检查")
        item = dict(title="T", reason="R", action="S", tasks=["B"])
        report = dict(evidence=first["evidence"], items=[item])
        with self.assertRaises(ValueError):
            board.save_review(self.db, runs, report, root)
        item["tasks"] = ["A"]
        board.save_review(self.db, runs, report, root)
        self.assertEqual(board.strategy(self.db, runs, root)["review"]["items"], [item])
        renamed = [dict(task="A", taskTitle="任务标题", workTitle="分工标题")]
        self.assertEqual(board.strategy(self.db, renamed, root)["review"]["items"], [item])
        self.assertTrue(board.strategy(self.db, [], root)["stale"])
        skill.write_text("新规则")
        updated = board.strategy(self.db, runs, root)
        self.assertEqual(len(updated["history"]), 2)
        self.assertEqual(updated["history"][0]["removed"], ["只读检查"])
        self.assertIsNone(updated["review"])
        with self.assertRaises(ValueError):
            board.save_review(self.db, runs, report, root)

    def test_canvas_snapshot(self):
        marker = "</script><script>alert(1)</script>"
        board.append(self.db, ("task", marker, "run"), "init")
        runs = board.history(self.db)
        snapshot = board.page(runs)
        self.assertNotIn(marker, snapshot)
        self.assertEqual({k:v for k,v in payload(snapshot).items() if k!="strategy"}, {"live": False, "runs": runs, "rankings": []})
        self.assertEqual({k:v for k,v in payload(board.page(runs, live=True)).items() if k!="strategy"}, {"live": True, "runs": runs, "rankings": []})
        self.assertNotIn("<script src=", snapshot)
        self.assertIn("vue v3.5.46", snapshot)
        self.assertIn("<title>Melon Board · 委派画布</title>", snapshot)
        self.assertIn("<strong>Melon Board</strong>", snapshot)
        self.assertNotIn("__ICON__", snapshot)
        self.assertEqual(snapshot.count("data:image/svg+xml;base64,"), 2)

    def test_usage_and_grading(self):
        self.feed([dict(event="init"), dict(event="result", status="SUCCESS", outcome="待复核",
                   exit_code=0, usage=dict(total_tokens=80, cache_read_tokens=60, extra="PRIVATE_MARKER"))])
        run, = board.history(self.db)
        key = run["run"]
        self.assertEqual(run["events"][-1]["usage"], dict(total_tokens=80, cache_read_tokens=60))
        report = dict(category="docs", strategy="read", reason="verified", scores={key:90},
                      quality=100, speed=80, rework_runs=[])
        with self.assertRaises(ValueError):
            board.evaluate(self.db, "sample", report)
        board.review(self.db, key, "accepted")
        partial = board.evaluate(self.db, "sample", report)
        self.assertEqual(partial["coverage"], 85)
        self.assertIsNone(partial["saved"])
        full = board.evaluate(self.db, "sample", dict(report, lead_tokens=10, baseline_tokens=100))
        self.assertEqual(full["saved"], 10)
        self.assertEqual(full["coverage"], 100)
        board.append(self.db, ("sample", "work", "next"), "start")
        self.assertNotIn("assessment", board.history(self.db)[0])

    def test_lead_baseline_survives_partial_agent_usage(self):
        board.append(self.db, ("t", "work", "r"), "failed")
        report = dict(category="docs", strategy="read", reason="verified", scores={"r": 20},
                      quality=60, speed=80, rework_runs=[], lead_tokens=0, baseline_tokens=100)
        result = board.evaluate(self.db, "t", report)
        self.assertEqual((result["lead_tokens"], result["baseline_tokens"]), (0, 100))
        self.assertIsNone(result["saved"])
        self.assertEqual(result["coverage"], 85)
        with self.assertRaises(ValueError):
            board.evaluate(self.db, "t", dict(report, baseline_tokens=0))

    def test_rankings_count_distinct_tasks(self):
        for task in ("a", "b", "c"):
            scores = {}
            for n in (1, 2):
                run = task + str(n)
                scores[run] = n * 40
                board.append(self.db, (task, "w", run), "submitted", selected_model="Test")
                board.review(self.db, run, "accepted")
            board.evaluate(self.db, task, dict(category="docs", strategy="read", reason="OK",
                           scores=scores, quality=100, speed=90, rework_runs=[task+"2"]))
            item, = board.rankings(board.history(self.db))
            self.assertEqual(item["eligible"], task=="c")
            self.assertEqual(item["score"], 60)
        self.assertEqual(item["samples"], 3)

    def run_cli(self, *args, input_text=None):
        return subprocess.run([sys.executable, board.__file__, "--db", str(self.path), *args],
                              input=input_text, text=True, capture_output=True)

    def test_auto_project_from_original_root_and_explicit_override(self):
        original = self.path.parent / "example-app"
        subprocess.run(["git", "init", "-q", str(original)], check=True)
        script = self.path.with_suffix(".py")
        script.write_text("print(" + repr(json.dumps(dict(event="result", status="SUCCESS", exit_code=0))) + ")")
        for task, project, flags in [("a", "example-app", ["--project-root", str(original)]),
                                     ("b", "explicit", ["--project", "explicit"]),
                                     ("c", None, [])]:
            proc = self.run_cli("run", *flags, task, "work", str(script), "--cwd", str(self.path.parent))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(board.history(self.db)[-1].get("project"), project)

    def test_project_and_takeover_keep_original_outcome(self):
        board.append(self.db, ("a", "x", "r1"), "failed", reason="超时")
        self.assertEqual(self.run_cli("project", "a", "sample", "--title", "示例").returncode, 0)
        self.assertEqual(self.run_cli("takeover", "r1", "已完成").returncode, 0)
        self.assertNotEqual(self.run_cli("takeover", "r1", "修改").returncode, 0)
        item = board.history(self.db)[0]
        self.assertEqual((item["project"], item["projectTitle"]), ("sample", "示例"))
        self.assertEqual(item["takeover"]["reason"], "已完成")
        self.assertEqual(item["events"][-1]["reason"], "超时")
        self.assertEqual(item["events"][-1]["kind"], "failed")
        board.append(self.db, ("a", "x", "r2"), "rejected")
        board.append(self.db, ("a", "x", "r3"), "accepted")
        for run in ("r2", "r3", "missing"):
            with self.assertRaises(ValueError):
                board.takeover(self.db, run, "不应接管")
        self.assertEqual(board.history(self.db)[-1]["project"], "sample")

    def test_titles_and_chinese_alias(self):
        board.append(self.db, ("t1", "w1", "r1"), "start")
        board.append(self.db, ("t1", "w1", "r2"), "submitted")
        board.append(self.db, ("t1", "w2", "r3"), "start")
        board.append(self.db, ("t2", "w1", "r4"), "start")
        before = [(r["task"], r["work"], r["run"], r["events"]) for r in board.history(self.db)]
        for r in board.history(self.db):
            self.assertNotIn("taskTitle", r)
            self.assertNotIn("workTitle", r)

        self.assertEqual(self.run_cli("title", "t1", "测").returncode, 0)
        by_run = {r["run"]: r for r in board.history(self.db)}
        self.assertEqual(by_run["r1"]["taskTitle"], "测")
        self.assertEqual(by_run["r2"]["taskTitle"], "测")
        self.assertEqual(by_run["r3"]["taskTitle"], "测")
        self.assertNotIn("workTitle", by_run["r1"])
        self.assertNotIn("taskTitle", by_run["r4"])

        self.assertEqual(self.run_cli("title", "t1", "V2.1看板", "w1", "task-1分工").returncode, 0)
        by_run = {r["run"]: r for r in board.history(self.db)}
        self.assertEqual((by_run["r1"]["taskTitle"], by_run["r1"]["workTitle"]), ("V2.1看板", "task-1分工"))
        self.assertEqual((by_run["r2"]["taskTitle"], by_run["r2"]["workTitle"]), ("V2.1看板", "task-1分工"))
        self.assertEqual(by_run["r3"]["taskTitle"], "V2.1看板")
        self.assertNotIn("workTitle", by_run["r3"])
        self.assertNotIn("taskTitle", by_run["r4"])
        self.assertNotIn("workTitle", by_run["r4"])

        self.assertEqual(self.run_cli("title", "t1", "一二三四五六七八九十").returncode, 0)
        reopened = board.connect(self.path)
        try:
            runs = board.history(reopened)
        finally:
            reopened.close()
        self.assertEqual([(r["task"], r["work"], r["run"], r["events"]) for r in runs], before)
        by_run = {r["run"]: r for r in runs}
        self.assertEqual((by_run["r1"]["taskTitle"], by_run["r1"]["workTitle"]), ("一二三四五六七八九十", "task-1分工"))

        script = self.path.with_suffix(".py")
        script.write_text("import sys\nprint(sys.stdin.read(),end='')\n")
        res = self.run_cli("run", "看板优化", "前端样式", str(script),
                           input_text=json.dumps(dict(event="init")) + "\n")
        self.assertEqual(res.returncode, 0)
        cn_run = board.history(self.db)[-1]
        self.assertEqual((cn_run["task"], cn_run["work"]), ("看板优化", "前端样式"))
        self.assertNotIn("taskTitle", cn_run)
        self.assertNotIn("workTitle", cn_run)

    def test_title_validation_and_atomicity(self):
        board.append(self.db, ("t1", "w1", "r1"), "start")
        board.append(self.db, ("t2", "w2", "r2"), "start")
        board.set_title(self.db, "t1", "原始主标题", "w1", "原始分工")

        for args in [
            ("title", "missing", "新主标题"),
            ("title", "t1", "新主标题", "missing", "新分工"),
            ("title", "t1", "新主标题", "w2", "跨任务分工"),
            ("title", "t1", "新主标题", "w1"),
            ("title", "t1", "新主标题", "w1", "english"),
        ]:
            self.assertNotEqual(self.run_cli(*args).returncode, 0)
        r1 = board.history(self.db)[0]
        self.assertEqual((r1["taskTitle"], r1["workTitle"]), ("原始主标题", "原始分工"))

        for bad in ("", "   ", "一二三四五六七八九十一", "english", "12345",
                    "标\n题", "标\t题", "标\x00题", "标\u200b题"):
            with self.assertRaises(ValueError, msg=bad):
                board.set_title(self.db, "t1", bad)
            with self.assertRaises(ValueError, msg=bad):
                board.set_title(self.db, "t1", "改标题", "w1", bad)
        r1 = board.history(self.db)[0]
        self.assertEqual((r1["taskTitle"], r1["workTitle"]), ("原始主标题", "原始分工"))

    def test_prompt_opt_in_and_private_read(self):
        from io import BytesIO
        from types import SimpleNamespace
        script = self.path.with_suffix(".py")
        script.write_text("import sys\nsys.stdout.buffer.write(sys.stdin.buffer.read())")
        text = '原始输入 </script> PRIVATE_PROMPT\n  第二行\n'
        for options in ([], ["--save-prompt"]):
            result = self.run_cli("run", *options, "测试", "实现", str(script), input_text=text)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, text)
        runs = board.history(self.db)
        self.assertNotIn("PRIVATE_PROMPT", board.page(runs))
        self.assertNotIn("PRIVATE_PROMPT", str(runs))

        def read(path, header=True):
            req = object.__new__(board.Handler)
            req.server = SimpleNamespace(server_port=9000, path=self.path)
            req.path, req.headers = path, {"Host": "127.0.0.1:9000"}
            if header:
                req.headers["X-Board-Prompt"] = "1"
            req.wfile = BytesIO()
            req.send_error = req.send_response = lambda status: setattr(req, "status", status)
            req.send_header = lambda *args: None
            req.end_headers = lambda: None
            req.do_GET()
            return req.status, req.wfile.getvalue()

        url = "/prompt/" + runs[1]["run"]
        self.assertEqual(read(url, False)[0], 404)
        self.assertEqual(json.loads(read(url)[1]), text)
        self.assertIsNone(json.loads(read("/prompt/" + runs[0]["run"])[1]))
        for page in ["/", "/events"]:
            self.assertNotIn(b"PRIVATE_PROMPT", read(page)[1])
