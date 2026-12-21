import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import routing
from scoring import rankings


class RoutingTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)/"models.db"
        self.presets = {k:"gemini-default" for k in routing.LABELS}
        cat = patch.object(routing,"CATALOG",dict(agy=["gemini-default"],codex=["gpt-test"],claude=["qwen3.8-flash"]))
        cat.start()
        self.addCleanup(cat.stop)
        self.policy = routing.routes(self.path,self.presets)

    def test_save_and_stale(self):
        updated = dict(self.policy["routes"],review="claude/qwen3.8-flash")
        routing.save(self.path,self.policy,updated)
        with self.assertRaises(RuntimeError):
            routing.save(self.path,self.policy,updated)
        current = routing.routes(self.path,self.presets)
        self.assertEqual(current["routes"], updated)
        self.assertEqual(current["history"][-1]["version"],0)

    def test_incompatible(self):
        for stage in ("acceptance","implement","complex","maintenance","rework"):
            with self.assertRaises(ValueError):
                routing.validate(self.policy,{**self.policy["routes"],stage:"claude/qwen3.8-flash"})
        with self.assertRaises(ValueError):
            routing.validate(self.policy,dict(self.policy["routes"],review="claude/wan3.0-video"))

    def test_suggestion_never_saves(self):
        answer = dict(routes=dict(review="claude/qwen3.8-flash"),reason="独立审查")
        mock = Mock(returncode=0,stdout=json.dumps(dict(response=json.dumps(answer))))
        with patch("routing.subprocess.run", return_value=mock) as call:
            result = routing.suggest(self.policy,[dict(eligible=False,category="private")])
        self.assertNotIn("private",call.call_args.kwargs["input"])
        self.assertEqual(result["routes"]["review"],"claude/qwen3.8-flash")
        self.assertFalse(self.path.exists())

    def test_distinct_worker(self):
        r = dict(task="a",run="r",assessment=dict(scores={"r":95},category="test"),events=[dict(selected_model="auto")])
        scores = rankings([r, dict(r, engine="Claude Code")])
        self.assertEqual({s["agent"] for s in scores},{"Claude Code","Antigravity"})
