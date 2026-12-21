"""Only a fake CLI is visible to the text review adapter."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import board

ADAPTER = Path(__file__).resolve().parent / "delegation/adapters/codex/run.py"

FAKE = r'''
import json, os, sys, time
from pathlib import Path

root = Path(__file__).resolve().parent
args = sys.argv[1:]
name = args[args.index("--model")+1]
(root / "called").write_text("yes")
assert Path.cwd() != root and not (Path.cwd() / "AGENTS.md").exists()
assert os.environ["MELON_BOARD_CODEX_CHILD"] == "1"
assert not {"MELON_BOARD_DB", "MELON_BOARD_RUN", "MELON_BOARD_POLICY", "OPENAI_API_KEY", "CODEX_THREAD_ID"} & os.environ.keys()
assert "test material" in sys.stdin.read() and "test material" not in args
assert args[0] == "exec" and args[-1] == "-"
assert args[args.index("--sandbox")+1] == "read-only"
assert {"--ephemeral", "--ignore-user-config", "--json", 'web_search="disabled"', 'approval_policy="never"'} <= set(args)
disabled = {args[i+1] for i, v in enumerate(args) if v == "--disable"}
assert {"multi_agent", "shell_tool", "plugins", "apps", "hooks", "view_image", "remote_plugin",
        "skill_search", "skill_mcp_dependency_install", "shell_snapshot", "memories"} <= disabled
enabled = {args[i+1] for i, v in enumerate(args) if v == "--enable"}
assert {"omit_skill_descriptions", "skip_host_skill_discovery"} <= enabled
def send(kind, **fields):
    print(json.dumps(dict(type=kind, **fields)), flush=True)

print("private details", file=sys.stderr)
send("thread.started", thread_id="thread-B")
if name in ("warning","blocked"):
    send("item.completed", item=dict(type="error",message="Under-development features enabled: omit_skill_descriptions" if name=="warning" else "private details"))
send("turn.started", **({"model":"wrong"} if name=="mismatch" else {}))
if name == "timeout":
    print("{", end="", flush=True)
    time.sleep(30)
if name == "auth":
    send("turn.failed", error={"message":"authentication required private details"})
if name == "progress":
    for index in ("m1", "m1", "m2"):
        send("item.completed", item=dict(id=index, type="agent_message",text="private details"))
        send("item.completed", item=dict(id=index, type="reasoning",text="private details"))
if name == "tool":
    send("item.started", item=dict(type="command_execution",command="private details"))
if name == "bad":
    print("private details")
if name == "error":
    send("error", message="private details")
if name == "failed":
    send("turn.failed", error="private details")
if name != "empty":
    send("item.completed", item=dict(type="agent_message",text="review answer"))
if name != "unfinished":
    send("turn.completed", usage=dict(input_tokens=10, output_tokens=7, reasoning_output_tokens=3,
                                      cached_input_tokens=2), **({"model":name} if name=="known" else {}))
if name == "nonzero":
    sys.exit(5)
'''


class CodexReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "AGENTS.md").write_text("untrusted")
        self.cli = self.root / "codex"
        self.cli.write_text("#!" + sys.executable + "\n" + FAKE)
        self.cli.chmod(0o700)

    def invoke(self, model, *extra, **environment):
        command = [sys.executable, str(ADAPTER), "--cwd", str(self.root),
                   "--stage", "review", "--engine", "codex", "--model", model, *extra]
        env = dict(PATH=str(self.root), HOME=str(self.root), OPENAI_API_KEY="hidden",
                   CODEX_THREAD_ID="parent", MELON_BOARD_POLICY="private", **environment)
        result = subprocess.run(command, input="test material", timeout=8, capture_output=True,
                                text=True, env=env)
        self.assertNotIn("private details", result.stdout + result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        return result, events

    def test_only_the_known_startup_warning_is_informational(self):
        self.assertEqual(self.invoke("warning")[0].returncode, 0)
        self.assertNotEqual(self.invoke("blocked")[0].returncode, 0)

    def test_thread_and_tokens_not_inferred_model_or_total(self):
        result, events = self.invoke("unknown")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([e["event"] for e in events], ["init", "result"])
        for item in events:
            self.assertEqual(item["thread_id"], "thread-B")
            self.assertEqual(item["engine"], "codex")
            self.assertEqual(item["requested_model"], "unknown")
            self.assertNotIn("selected_model", item)
        last = events[-1]
        self.assertEqual(last["status"], "SUCCESS")
        self.assertEqual(last["outcome"], "待复核")
        self.assertEqual(last["response"], "review answer")
        self.assertEqual(last["usage"], dict(input_tokens=10, output_tokens=7,
                                             thinking_tokens=3, cache_read_tokens=2))
        self.assertEqual(self.invoke("known")[1][-1]["selected_model"], "known")

    def test_board_captures_requested_and_observed_models_separately(self):
        path = self.root / "test.db"
        with closing(board.connect(path)) as db:
            board.decision.update(db, "demo", "plan", dict(
                base=0, goal="复核", reason="独立验证", choice="delegate",
                criteria={"a": "核对模型"}, works={"review": dict(owner="Codex", criteria=["a"])}))
        command = [sys.executable, str(ADAPTER.parents[3] / "board.py"), "--db", str(path),
                   "run", "--project", "demo", "demo", "review", "--cwd", str(self.root),
                   "--engine", "codex", "--stage", "review", "--model", "unknown"]
        result = subprocess.run(command, input="test material", capture_output=True, text=True,
                                timeout=8, env=dict(PATH=str(self.root), HOME=str(self.root)))
        self.assertEqual(result.returncode, 0, result.stderr)
        db = sqlite3.connect(path)
        try:
            self.assertEqual(db.execute("SELECT engine FROM run_engines").fetchall(), [("Codex",)])
            self.assertEqual(db.execute("SELECT * FROM run_routes").fetchone()[1:],
                             ("review", "unknown", "thread-B"))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM model_choices").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_prompts").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT kind FROM events ORDER BY seq DESC LIMIT 1").fetchone(),
                             ("submitted",))
        finally:
            db.close()

    def test_requires_single_complete_turn_and_clean_exit(self):
        for model, failure in (("empty", "evidence"), ("nonzero", "execution"),
                               ("unfinished", "protocol"), ("bad", "protocol"),
                               ("error", "execution"), ("failed", "execution"),
                               ("auth", "auth"), ("tool", "permission"), ("mismatch", "model_mismatch")):
            with self.subTest(model=model):
                result, events = self.invoke(model)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(events[-1]["event"], "result")
                self.assertEqual(events[-1]["status"], "ERROR")
                self.assertFalse(events[-1]["response"])
                self.assertEqual(events[-1]["failure_code"], failure)
                self.assertEqual(events[-1]["engine"], "codex")

    def test_dynamic_profile_and_deduplicated_progress(self):
        result, events = self.invoke("progress")
        self.assertEqual(result.returncode, 0)
        self.assertEqual([e["event"] for e in events], ["init", "step_update", "step_update", "result"])
        self.assertEqual([e["phase"] for e in events], ["waiting", "responding", "responding", "responding"])
        self.assertEqual(events[0]["timeout"]["mode"], "dynamic")
        self.assertEqual(events[0]["timeout"]["profile"], "review")
        self.assertEqual(events[0]["timeout"]["grace_seconds"], 120)
        result, events = self.invoke("unknown", "--timeout-profile", "assets",
                                     "--idle-timeout", "7", "--max-timeout", "8")
        self.assertEqual(result.returncode, 0)
        t = events[0]["timeout"]
        self.assertEqual((t["profile"], t["idle_seconds"], t["max_seconds"], t["grace_seconds"]),
                         ("assets", 7, 8, 0))
        result, events = self.invoke("timeout", "--idle-timeout", "1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(events[-1]["failure_code"], "timeout_idle")

    def test_reject_before_start(self):
        for extra in (("--edit","file"), ("--require-read","file"), ("--stage","implement"),
                      ("--timeout", "2", "--max-timeout", "3"), ("--conversation","x"), ("--timeout","0"), ("--model","current")):
            self.assertEqual(self.invoke("unknown", *extra)[0].returncode, 2)
        self.assertEqual(self.invoke("known", MELON_BOARD_CODEX_CHILD="1")[0].returncode, 2)
        self.assertFalse((self.root / "called").exists())

    def test_partial_output_cannot_prevent_timeout(self):
        result, events = self.invoke("timeout", "--timeout", "1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(events[-1]["timeout"]["reason"], "limit")
        self.assertEqual(events[-1]["timeout"]["mode"], "fixed")
        self.assertEqual(events[-1]["failure_code"], "timeout_limit")

    def test_board_stop(self):
        path = self.root / "board.db"
        db = sqlite3.connect(path)
        with db:
            db.execute("CREATE TABLE run_controls(run TEXT,extra INTEGER,stop INTEGER)")
            db.execute("INSERT INTO run_controls VALUES('run',0,1)")
        db.close()
        result, events = self.invoke("timeout", MELON_BOARD_DB=str(path), MELON_BOARD_RUN="run")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(events[-1]["timeout"]["reason"], "stopped")
        self.assertEqual(events[-1]["failure_code"], "stopped")

    def test_missing_cli_has_terminal_event(self):
        self.cli.unlink()
        result, events = self.invoke("known")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(events[-1]["status"], "ERROR")
        self.assertIsNone(events[-1]["exit_code"])
        self.assertEqual(events[-1]["failure_code"], "launch")
