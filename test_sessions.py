"""Exercise the Board and bundled adapters with fake, isolated executor CLIs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import board
import merge_history
from delegation import decision, sessions

CLI = r'''
import json, os, sys, time
from pathlib import Path
args=sys.argv[1:]
home=Path.home()
engine=Path(sys.argv[0]).name
model=args[args.index("--model")+1]
assert "MELON_BOARD_SESSION" not in os.environ
assert "--continue" not in args and "--last" not in args
marker=home/(engine+".state")
flag={"claude":"--resume", "codex":"resume", "agy":"--conversation"}[engine]
if flag in args:
    provider=args[args.index(flag)+1]
    assert marker.read_text()==provider+" "+str(Path.cwd())
    assert "first-material" not in (" ".join(args) if engine=="agy" else sys.stdin.read())
else:
    provider=args[args.index("--session-id")+1] if engine=="claude" else "private-"+engine
    marker.write_text(provider+" "+str(Path.cwd()))
if (home/"mismatch").exists():
    provider="different"
def send(**data): print(json.dumps(data),flush=True)
if engine=="claude":
    assert "--no-session-persistence" not in args and args[args.index("--tools")+1]==""
    send(type="system",subtype="init",session_id=provider)
    if (home/"timeout").exists(): time.sleep(10)
    send(type="result",session_id=provider,result="done",model=model)
elif engine=="agy":
    send(event="init",conversation_id=provider,init=dict(cwd=str(Path.cwd()),model=model))
    send(event="result",conversation_id=provider,result=dict(status="SUCCESS",response="done",conversation_id=provider))
else:
    assert "--ephemeral" not in args and args[args.index("--sandbox")+1]=="read-only"
    send(type="thread.started",thread_id=provider)
    send(type="turn.started")
    send(type="item.completed",item=dict(type="agent_message",text="done"))
    send(type="turn.completed")
'''


class Sessions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.path = self.home / "events.db"
        self.db = board.connect(self.path)
        self.addCleanup(self.db.close)
        config = self.home / ".zsh/conf.d/claude.zsh"
        config.parent.mkdir(parents=True)
        config.write_text("export ANTHROPIC_BASE_URL=$FAKE_URL\nexport ANTHROPIC_AUTH_TOKEN=$FAKE_TOKEN\n")
        self.engines = ("claude","agy","codex")
        for engine in self.engines:
            cli = self.home / engine
            cli.write_text("#!" + sys.executable + "\n" + CLI)
            cli.chmod(0o700)
        self.plan()

    def plan(self, base=0):
        decision.update(self.db, "task", "plan", dict(base=base, choice="delegate", goal="会话验证",
            reason="验收", criteria={"check":"会话隔离"}, works={
                name:dict(owner=name, criteria=["check"]) for name in self.engines}))

    def invoke(self, engine="claude", parent=None, *flags, stage="design", model="qwen-test",
               success=True, extra=()):
        command = [sys.executable, str(Path(board.__file__)), "--db",str(self.path),"run"]
        command.extend(["--recover",parent] if parent else ["--keep-session"])
        result = subprocess.run([*command,*flags,"task",engine,"--cwd",str(self.home),"--stage",stage,
            "--engine",engine,"--model",model,*extra],input="follow-up" if parent else "first-material",
            text=True, capture_output=True, timeout=7, env=dict(PATH=str(self.home),HOME=str(self.home),
                FAKE_URL="https://token-plan.cn-beijing.maas.aliyuncs.com/",FAKE_TOKEN="dummy"))
        self.assertEqual(result.returncode==0,success,result.stderr+result.stdout)
        return board.history(self.db)[-1] if result.stdout else None

    def test_all_executors_resume_without_replaying_or_exporting_ids(self):
        for name in self.engines:
            with self.subTest(name=name):
                first = self.invoke(name)["run"]
                board.review(self.db,first,"accepted")
                second = self.invoke(name,first)
                self.assertNotEqual(first,second["run"])
                self.assertEqual(second["session"]["parent"],first)
                self.assertEqual(second["session"]["action"],"resume")
                saved, = self.db.execute("SELECT provider_id FROM run_sessions WHERE run=?",(first,)).fetchone()
                self.assertNotIn(saved,json.dumps(board.history(self.db)))
                self.assertNotIn("first-material",board.page(board.history(self.db)))
                board.review(self.db,second["run"],"accepted")
                (self.home/"mismatch").touch()
                failed = self.invoke(name,second["run"],success=False)
                self.assertEqual(failed["events"][-1]["failure"]["code"],"protocol")
                self.assertEqual(sessions.advice(self.db,failed["run"])[0],"handoff")
                (self.home/"mismatch").unlink()

    def test_timeout_resume_and_no_duplicate_child(self):
        marker=self.home/"timeout"
        marker.touch()
        failed=self.invoke(success=False,extra=["--timeout","1"])
        marker.unlink()
        self.assertEqual(failed["events"][-1]["failure"]["code"],"timeout_limit")
        parent=failed["run"]
        self.assertEqual(sessions.advice(self.db,parent)[0],"resume")
        resumed=self.invoke("claude",parent)
        self.assertEqual(resumed["retryOf"],parent)
        self.assertIsNone(self.invoke("claude",parent,success=False))
        self.assertEqual(len(board.history(self.db)),2)

    def test_scope_revision_and_review_isolation(self):
        self.assertIsNone(self.invoke(stage="review",success=False))
        self.assertIsNone(self.invoke("agy",extra=["--conversation","other"],success=False))
        parent=self.invoke()["run"]
        self.assertIsNone(self.invoke("claude",parent,success=False))
        board.review(self.db,parent,"accepted")
        self.assertIsNone(self.invoke("codex",parent,success=False))
        self.assertIsNone(self.invoke("claude",parent,model="qwen-other",success=False))
        self.assertIsNone(self.invoke("claude",parent,"--project","other",success=False))
        self.plan(1)
        self.assertIsNone(self.invoke("claude",parent,"--checked",success=False))
        self.assertIsNone(self.invoke("claude",parent,"--recovery","handoff",success=False))
        handoff=self.invoke("claude",parent,"--recovery","handoff","--checked","--keep-session")
        self.assertEqual(handoff["session"]["action"],"handoff")
        self.assertEqual(self.db.execute("SELECT COUNT(DISTINCT provider_id) FROM run_sessions").fetchone(),(2,))

    def test_write_recovery_requires_check_and_same_targets(self):
        first=self.invoke("agy",stage="implement",extra=["--edit","a"])["run"]
        board.review(self.db,first,"rejected","需要返工")
        self.assertIsNone(self.invoke("agy",first,stage="implement",extra=["--edit","a"],success=False))
        self.assertIsNone(self.invoke("agy",first,"--checked",stage="implement",extra=["--edit","b"],success=False))
        self.invoke("agy",first,"--checked",stage="implement",extra=["--edit","a"])

    def test_recovery_after_stop_requires_explicit_choice(self):
        rid=self.invoke()["run"]
        board.review(self.db,rid,"rejected","人工停止",failure_code="stopped")
        self.assertEqual(sessions.advice(self.db,rid)[0],"check")
        self.assertIsNone(self.invoke("claude",rid,success=False))
        restarted=self.invoke("claude",rid,"--checked","--recovery","restart","--keep-session")
        self.assertEqual(restarted["session"]["action"],"restart")
        self.assertEqual(self.db.execute("SELECT COUNT(DISTINCT provider_id) FROM run_sessions").fetchone(),(2,))
        board.review(self.db,restarted["run"],"rejected","主控接管")
        board.takeover(self.db,restarted["run"],"已接管")
        self.assertIsNone(self.invoke("claude",restarted["run"],"--checked",success=False))

    def test_history_import_and_close_release_handles(self):
        rid=self.invoke()["run"]
        board.review(self.db,rid,"accepted")
        out=self.home/"import.db"
        merge_history.merge([("archive",self.path)],out)
        imported=board.connect(out)
        self.addCleanup(imported.close)
        self.assertEqual(sessions.advice(imported,rid)[0],"handoff")
        self.assertEqual(sessions.advice(self.db,rid)[0],"resume")
        for name in self.engines:
            report=dict(version=1,summary="已核验",evidence="测试通过")
            report.update(dict(run=rid) if name=="claude" else dict(source="lead"))
            decision.update(self.db,"task","handoff",report,name)
        decision.update(self.db,"task","close",dict(version=1,summary="完成",evidence="测试通过"))
        self.assertEqual(self.db.execute("SELECT provider_id,slot FROM run_sessions").fetchone(),(None,None))
        with self.assertRaisesRegex(ValueError,"结项"):
            sessions.advice(self.db,rid)
