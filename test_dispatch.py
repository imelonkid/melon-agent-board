"""Exercise the actual board CLI with an isolated installation and no model calls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import board


FAKE = r'''
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
run = os.environ["MELON_BOARD_RUN"]
db = Path(os.environ["MELON_BOARD_DB"])
assert Path(os.environ["MELON_BOARD_POLICY"]) == db.with_suffix(".timeouts.db")
with (db.parent / "calls").open("a") as f:
    print(json.dumps([run, args]), file=f)
binding = json.loads(os.environ.get("MELON_BOARD_SESSION","null"))
if "--require-read" in args:
    assert binding is None
prompt = sys.stdin.read()
stage = args[args.index("--stage")+1]
patch = stage in ("small", "unit", "fix")
print(json.dumps(dict(event="init", stage=stage, conversation_id="author-session" if binding else None, engine="claude" if patch else "agy",
                      model=args[args.index("--model")+1] if "--model" in args else None)))
if patch:
    answer = json.dumps(dict(edits=[dict(file="file.txt", old="before", new="after")]))
elif "--require-read" in args and "change.json" in args:
    packet = json.loads((Path(args[args.index("--cwd")+1]) / "change.json").read_text())
    assert packet["after"] == {"file.txt":"after"}
    answer = json.dumps(dict(decision=os.getenv("VERDICT", "pass"), reason="checked",
                             revision=prompt.split()[-1]))
else:
    answer = prompt
print(json.dumps(dict(event="result", status="SUCCESS", exit_code=0, outcome="待复核", response=answer)))
'''


class DispatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "test home"
        self.script = self.home / "isolated/delegate.py"
        self.script.parent.mkdir(parents=True)
        self.script.write_text(FAKE)
        self.db = self.root / "test.db"
        self.connection = board.connect(self.db)
        self.addCleanup(self.connection.close)
        self.file = self.root / "file.txt"
        self.file.write_text("before")
        self.options = ["--cwd", str(self.root), "--edit", self.file.name]
        self.check = ["--check", sys.executable, "-c",
                      "from pathlib import Path; assert Path('file.txt').read_text() == 'after'",
                      "--stage", "test-argument"]

    def cli(self, *args, verdict="pass"):
        bootstrap = ("from pathlib import Path; import sys,board,routing; "
                     "routing.SCRIPTS['agy']=Path(sys.argv.pop(1)); sys.exit(board.main())")
        return subprocess.run([sys.executable, "-c", bootstrap, str(self.script), "--db", str(self.db), *args],
                              cwd=Path(board.__file__).parent,
                              env=dict(os.environ, CODEX_HOME=str(self.home), VERDICT=verdict),
                              input="sample input", text=True, capture_output=True)

    def calls(self):
        return [json.loads(line) for line in (self.root/"calls").read_text().splitlines()]

    def plan(self, task, work):
        board.decision.update(self.connection, task, "plan", dict(
            base=0, choice="delegate", goal="核对范围", reason="需要独立执行",
            criteria={"check": "通过检查"}, works={work: dict(owner="执行者", criteria=["check"])}))

    def test_decide_before_dispatch(self):
        for flags in [("--stage", "review", "--cwd", str(self.root)),
                      ("--stage", "unit", *self.options, *self.check)]:
            with self.subTest(flags=flags):
                result = self.cli("run", "task", "work", *flags)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("task plan", result.stderr)
        self.assertFalse((self.root / "calls").exists())
        self.assertFalse(board.history(self.connection))

    def test_single_capture_and_no_default_prompt_storage(self):
        self.plan("task", "review")
        flags = ["--cwd", str(self.root), "--stage", "review", "--engine", "agy"]
        result = self.cli("run", "--project", "demo", "task", "review", *flags)
        self.assertEqual(result.returncode, 0, result.stderr)
        run, = board.history(self.connection)
        self.assertEqual(self.calls(), [[run["run"], flags]])
        self.assertEqual(run["project"], "demo")
        self.assertEqual(run["events"][-1]["kind"], "submitted")
        self.assertEqual(json.loads(result.stdout.splitlines()[-1])["response"], "sample input")
        self.assertFalse(self.connection.execute("SELECT 1 FROM run_prompts").fetchall())

    def test_only_author_can_resume_after_independent_review_rejected(self):
        self.plan("task","change")
        args = ["task","change","--stage","unit",*self.options,*self.check]
        first = self.cli("run","--keep-session",*args,verdict="fail")
        self.assertNotEqual(first.returncode,0)
        self.assertEqual(self.file.read_text(),"before")
        author, reviewer = board.history(self.connection)
        self.assertNotIn("session",reviewer)
        recovery = self.cli("run","--recover",author["run"],"--checked",*args)
        self.assertEqual(recovery.returncode,0,recovery.stderr)
        self.assertEqual(self.file.read_text(),"after")
        _,_,second,fresh = board.history(self.connection)
        self.assertEqual(second["session"]["parent"],author["run"])
        self.assertNotIn("session",fresh)
        self.assertNotEqual(reviewer["run"],fresh["run"])
        self.assertEqual(second["audit"]["verdict"],"tested")

    def test_plan_binds_agent_and_model_before_invocation(self):
        board.decision.update(self.connection, "bound", "plan", dict(
            base=0, choice="delegate", goal="核对范围", reason="需要独立执行",
            criteria={"check": "通过检查"}, works={"work": dict(owner="Antigravity", role="reviewer",
                        model="gemini-4-neon-medium", criteria=["check"])}))
        flags = ["run", "bound", "work", "--cwd", str(self.root), "--stage", "review"]
        for override in ([], ["--engine", "claude", "--model", "qwen3.8-flash"]):
            result = self.cli(*flags, *override)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("与计划不一致", result.stderr)
        result = self.cli(*flags, "--model", "private/not-a-model")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("模型标识", result.stderr)
        self.assertFalse((self.root/"calls").exists())
        self.assertFalse(board.history(self.connection))
        result = self.cli(*flags, "--model", "gemini-4-neon-medium")
        self.assertEqual(result.returncode, 0, result.stderr)
        run, = board.history(self.connection)
        self.assertEqual(run["resolution"]["reason"], "显式模型")
        self.assertEqual(run["resolution"]["plannedOwner"], "Antigravity")
        self.assertEqual(run["resolution"]["role"], "reviewer")
        self.assertEqual(run["resolution"]["plannedModel"], "gemini-4-neon-medium")
        self.assertEqual(run["resolution"]["observed"], "gemini-4-neon-medium")

    def test_controlled_dispatch_and_legacy_code_share_review_and_test(self):
        for action, stage in [("run", "unit"), ("code", "small")]:
            with self.subTest(action=action):
                self.file.write_text("before")
                if action == "run":
                    self.plan(stage, "change")
                result = self.cli(action, "--project", "demo", stage, "change", "--stage="+stage,
                                  *self.options, *self.check)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.file.read_text(), "after")
                author, reviewer = board.history(self.connection)[-2:]
                self.assertEqual([author["project"], reviewer["project"]], ["demo", "demo"])
                self.assertEqual(self.calls()[-2][0], author["run"])
                self.assertEqual(reviewer["events"][-1]["kind"], "accepted")
                self.assertEqual(author["events"][-1]["kind"], "submitted")
                board.review(self.connection, author["run"], "accepted")
        self.assertEqual(len(self.calls()), 4)
        self.assertFalse(self.connection.execute("SELECT 1 FROM run_prompts").fetchall())

    def test_model_for_patch_review_is_independent_of_text_review(self):
        from unittest.mock import patch
        import routing
        path = board.policy_path(self.db).with_suffix(".routes.db")
        with patch.dict(routing.CATALOG, agy=["audit-model"], claude=["qwen3.8-flash"]):
            current = routing.routes(path)
            routing.save(path, current, dict(current["routes"], patch_review="agy/audit-model",
                                              review="claude/qwen3.8-flash"))
        self.plan("受控测试", "生成测试")
        result = self.cli("run", "受控测试", "生成测试", "--stage", "unit", *self.options, *self.check)
        self.assertEqual(result.returncode, 0, result.stderr)
        args = self.calls()[1][1]
        self.assertEqual(args[args.index("--model")+1], "audit-model")
        self.assertEqual(args[args.index("--stage")+1], "patch_review")
        self.assertIn("--require-read", args)

    def test_scored_run_uses_bound_stage_and_refuses_mismatch(self):
        data = (Path(board.__file__).parent/"docs/examples/自然生态.json").read_text()
        result = subprocess.run([sys.executable, board.__file__, "--db", str(self.db),
                                 "task", "decide", "生态", "--allow", "agy", "--apply"],
                                input=data, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        flags = ["run", "生态", "开发-鸭群", *self.options]
        for args in [["--stage", "implement"], ["--model", "other-model"]]:
            failure = self.cli(*flags, *args)
            self.assertNotEqual(failure.returncode, 0)
            self.assertIn("评分计划", failure.stderr)
        self.assertFalse((self.root/"calls").exists())
        premature = self.cli(*flags)
        self.assertNotEqual(premature.returncode, 0)
        self.assertFalse((self.root/"calls").exists())
        db = self.connection
        plan = board.decision.view(db, "生态")["plan"]
        for work in plan["works"]:
            if work == "开发-鸭群":
                break
            report = dict(version=1, summary="已交接", evidence="模拟执行")
            if plan["assessment"]["resolved"][work]["lead"]:
                report["source"] = "lead"
            else:
                opts = self.options if plan["assessment"]["resolved"][work]["stage"] == "complex" else ["--cwd", str(self.root)]
                attempt = self.cli("run", "生态", work, *opts)
                self.assertEqual(attempt.returncode, 0, attempt.stderr)
                report["run"] = self.calls()[-1][0]
                board.review(db, report["run"], "accepted")
            board.decision.update(db, "生态", "handoff", report, work)
        result = self.cli(*flags)
        self.assertEqual(result.returncode, 0, result.stderr)
        args = self.calls()[-1][1]
        self.assertEqual(args[args.index("--stage")+1], "complex")

    def test_scored_delivery_to_closure(self):
        from delegation.decision import planning
        import routing
        data = json.loads((Path(board.__file__).parent/"docs/examples/自然生态.json").read_text())
        snapshot = planning.prepare(data, planning.load_policy(planning.DEFAULT_POLICY),
                                    routing.routes(None), ["agy"])
        task = "生态全流程"
        db = self.connection
        board.decision.update(db, task, "plan", planning.to_plan(snapshot), assessment=snapshot)
        for work in snapshot["works"]:
            report = dict(version=1, summary="模拟交接", evidence="临时库及测试适配器")
            target = snapshot["resolved"][work]
            if target["lead"]:
                report["source"] = "lead"
            else:
                flags = self.options if target["stage"] in ("complex","implement") else ["--cwd",str(self.root)]
                result = self.cli("run", task, work, *flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                run = self.calls()[-1][0]
                board.review(db, run, "accepted")
                report["run"] = run
            board.decision.update(db, task, "handoff", report, work)
        board.decision.update(db, task, "close", dict(version=1, summary="通过", evidence="全部已验收"))
        doc = board.decision.view(db, task)
        self.assertTrue(doc["closed"])
        self.assertEqual(doc["missing"], [])
        self.assertEqual(len(doc["runs"]), 6)
        self.assertEqual(len(doc["handoffs"]), 8)

    def test_explicit_legacy_script_remains_draft_only(self):
        legacy = self.script.rename(self.root / "legacy.py")
        flags = ["--cwd", str(self.root), "--stage", "small"]
        result = self.cli("run", "task", "draft", str(legacy), *flags)
        self.assertEqual(result.returncode, 0, result.stderr)
        run, = board.history(self.connection)
        self.assertEqual(self.calls(), [[run["run"], flags]])
        self.assertEqual(self.file.read_text(), "before")
        with self.assertRaisesRegex(ValueError, "独立 agy 审核"):
            board.review(self.connection, run["run"], "accepted")

    def test_rejected_patch_does_not_write(self):
        self.plan("task", "change")
        result = self.cli("run", "task", "change", "--stage", "fix",
                          *self.options, *self.check, verdict="fail")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.file.read_text(), "before")

    def test_missing_terminal_fails_even_when_child_exits_zero(self):
        self.plan("task", "change")
        self.script.write_text("print('{\"event\":\"init\"}')")
        result = self.cli("run", "task", "change", "--cwd", str(self.root), "--stage", "review")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(board.history(self.connection)[0]["events"][-1]["kind"], "unknown")

    def test_invalid_request_never_starts_a_model(self):
        for flags in [
            ["task", "change", "--stage", "small", *self.options],
            ["--save-prompt", "task", "change", "--stag", "small", *self.options],
            ["task", "change", "--stage", "review", "--engine", "codex", "--engine", "agy", *self.options],
            ["--save-prompt", "task", "change", "--stage", "unit", *self.options, *self.check],
            ["task", "change", "--stage", "review", "--stage", "fix", *self.options, *self.check],
            ["task", "change", "--stage", "review", *self.options, *self.check],
        ]:
            with self.subTest(flags=flags):
                self.assertNotEqual(self.cli("run", *flags).returncode, 0)
        self.script.unlink()
        missing = self.cli("run", "task", "work", "--cwd", str(self.root), "--stage", "review")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("找不到委派脚本", missing.stderr)
        self.assertFalse((self.root/"calls").exists())
        self.assertEqual(board.history(self.connection), [])
