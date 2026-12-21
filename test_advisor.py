import json
import os
import threading
import subprocess
from http.client import HTTPConnection
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import advisor
import board
import routing
from policy_store import load_policy
from strategy import save_review


class AdvisorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)/"events.db"
        self.db_path = path
        home = patch.dict(os.environ, CODEX_HOME=temp.name)
        home.start()
        self.addCleanup(home.stop)
        folder = path.parent/"skills/antigravity-delegate/scripts"
        folder.mkdir(parents=True)
        (folder.parent/"SKILL.md").write_text("test")
        presets = dict.fromkeys(routing.LABELS,"gemini-test")
        (folder/"delegate.py").write_text(f"STAGE_MODELS = {presets!r}")
        self.path = board.policy_path(path)
        self.db = board.connect(path)
        self.addCleanup(self.db.close)
        self.enter_catalog = patch.object(routing,"CATALOG",dict(codex=[],agy=["gemini-test"],
                                claude=["qwen3.8-flash","qwen4-max","deepseek-v4-pro"]))
        self.enter_catalog.start()
        self.addCleanup(self.enter_catalog.stop)
        self.runs = []

    def state(self):
        return board.board_strategy(self.db,self.runs)

    def populate(self):
        for i in range(5):
            key = "hidden-task"+str(i)
            event = dict(kind="failed" if i<2 else "accepted", selected_model="gemini-test",
                         timeout=dict(profile="implement", version=0, reason="idle" if i<2 else ""))
            self.runs.append(dict(task=key, work="dev", run=key, events=[event],
                                  assessment=dict(category="hidden-category",scores={key:77},rework_runs=[])))

    def test_empty(self):
        state = self.state()
        self.assertEqual(state["optimization"]["local"],[])
        with self.assertRaises(ValueError):
            advisor.diagnose(self.db,[],state)

    def test_stopped_and_unknown_are_not_successes(self):
        self.populate()
        self.runs[0]["events"][0]["timeout"]["reason"]="stopped"
        del self.runs[1]["events"][0]["timeout"]
        self.assertEqual(len(advisor.observations(self.runs)),3)
        self.assertFalse(any("change" in row for row in self.state()["optimization"]["local"]))

    def test_confirmed_once(self):
        self.populate()
        state=self.state()
        c=state["optimization"]["local"][0]["change"]
        with self.assertRaises(RuntimeError):
            advisor.apply_change(self.path,state,dict(c,value=123))
        self.assertFalse(self.path.exists())
        advisor.apply_change(self.path,state,c)
        self.assertEqual(load_policy(self.path)["profiles"]["implement"]["idle"],12)
        with self.assertRaises(RuntimeError):
            advisor.apply_change(self.path,self.state(),c)
        self.assertEqual(self.state()["optimization"]["stats"]["effects"][1]["before"]["timeouts"],2)

    def test_anonymous_diagnosis_and_stale_history(self):
        self.populate()
        state=self.state()
        self.assertEqual(state["optimization"]["added"],5)
        answer=json.dumps(dict(routes={},reason="保留分工"))
        reply=Mock(returncode=0,stdout=json.dumps(dict(response=answer)))
        with patch("routing.subprocess.run",return_value=reply) as call:
            advisor.diagnose(self.db,self.runs,state)
        prompt=call.call_args.kwargs["input"]
        self.assertNotIn("hidden-",prompt)
        self.assertIn("reworked",prompt)
        self.assertFalse(self.path.exists())
        opt=self.state()["optimization"]
        self.assertEqual(opt["added"],0)
        self.assertFalse(opt["reports"][0]["stale"])
        save_review(self.db,self.runs,dict(evidence=state["evidence"],items=[
            dict(title="复查",reason="原因",action="动作",tasks=["hidden-task0"])]))
        self.runs.pop()
        reports=self.state()["optimization"]["reports"]
        self.assertEqual(len(reports),2)
        self.assertTrue(all(r["stale"] for r in reports))

    def test_only_comparable_models_can_be_applied(self):
        self.populate()
        candidate="claude/deepseek-v4-pro"
        def request():
            state=self.state()
            result=dict(routes=dict(state["models"]["routes"],small=candidate),reason="模型复核")
            with patch("routing.suggest",return_value=result):
                advisor.diagnose(self.db,self.runs,state)
            return self.state()["optimization"]["reports"][0]["changes"]
        self.assertEqual(request(),[])
        for i in range(6):
            key=str(i)
            model="qwen4-max" if i<3 else "deepseek-v4-pro"
            self.runs.append(dict(task=key,run=key,work="test",engine="Claude Code",
                                   events=[dict(kind="accepted",selected_model=model)],
                                   assessment=dict(category="test",scores={key:90})))
        c,=request()
        self.assertEqual(c["stage"],"small")
        advisor.apply_change(self.path,self.state(),c)
        self.assertEqual(self.state()["models"]["routes"]["small"],candidate)
        self.assertTrue(self.state()["optimization"]["reports"][0]["stale"])

    def test_old_incidents_do_not_stay_urgent(self):
        def read_tone():
            return next(item["tone"] for item in self.state()["optimization"]["local"]
                        if "读取" in item["metric"])
        run = dict(task="a",work="x",run="1",events=[dict(kind="failed",reason="文件读取失败")])
        self.runs.append(run)
        self.assertEqual(read_tone(),"bad")
        run["takeover"] = {"reason":"接管"}
        self.assertEqual(read_tone(),"warn")
        del run["takeover"]
        self.runs.append(dict(run,run="2",events=[dict(kind="accepted")]))
        self.assertEqual(read_tone(),"warn")

    def test_diagnose_http_status_and_recovery(self):
        board.append(self.db,("task","work","r"),"accepted")
        board.evaluate(self.db,"task",dict(category="private",strategy="test",reason="test",
                      scores={"r":92},quality=92,speed=90,rework_runs=[]))
        self.runs=board.history(self.db)
        key=self.state()["optimization"]["key"]
        server=board.ThreadingHTTPServer(("127.0.0.1",0),board.Handler)
        server.path=self.db_path
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.shutdown)

        def post(body):
            conn=HTTPConnection(*server.server_address,timeout=5)
            try:
                conn.request("POST","/diagnose",json.dumps(body),
                             {"Origin":f"http://127.0.0.1:{server.server_port}",
                              "Content-Type":"application/json","X-Board-Action":"1"})
                res=conn.getresponse()
                data=json.loads(res.read())
                self.assertNotIn("sensitive",str(data))
                return res.status
            finally:
                conn.close()

        self.assertEqual(post([]),400)
        self.assertEqual(post({"key":"stale"}),409)
        def reply(text):
            return Mock(returncode=0,stdout=json.dumps(dict(response=text,status="SUCCESS")))
        with patch("routing.subprocess.run",side_effect=[
                reply("sensitive"),reply('{"routes":{"small":"claude/auto"},"reason":"test"}'),
                subprocess.TimeoutExpired("cli",160),
                reply('```JSON\n{"reason":"建议一\n建议二"}\n```')]):
            for status in (502,502,504):
                self.assertEqual(post({"key":key}),status)
                self.assertFalse(self.state()["optimization"]["reports"])
            self.assertEqual(post({"key":key}),200)
        opt=self.state()["optimization"]
        self.assertEqual(opt["reports"][0]["reason"],"建议一\n建议二")
        self.assertFalse(opt["reports"][0]["stale"])
        self.assertFalse(self.path.exists())
