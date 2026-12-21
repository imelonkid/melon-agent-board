import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import board
import coding


class CodingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root/"a.py"
        self.file.write_text("a=1")
        self.db = board.connect(self.root/"events.db")
        self.addCleanup(self.db.close)
        self.args = SimpleNamespace(db=self.root/"events.db",cwd=self.root,edit=["a.py"],stage="small",
                                    work="small",project=None,model=None,task="qa",check=[sys.executable,"-c","pass"])
        self.verdict = "pass"

    def fake(self,path,task,work,command,source,project,internal):
        run=internal["role"]
        internal["run"]=run
        board.append(self.db,(task,work,run),"submitted")
        with self.db:
            if run=="author":
                self.db.execute("INSERT INTO run_engines VALUES('author','Claude Code')")
                self.db.execute("INSERT INTO code_reviews(author) VALUES('author')")
                internal["response"]=json.dumps({"edits":[{"file":"a.py","old":"1","new":"2"}]})
            else:
                self.assertIn("--require-read",command)
                self.assertEqual(command[command.index("--engine")+1],"agy")
                self.db.execute("UPDATE code_reviews SET reviewer='reviewer'")
                internal["response"]=json.dumps(dict(decision=self.verdict,reason="checked",
                                                     revision=coding.digest({"a.py":"a=2"})))
        if run=="reviewer":
            with self.assertRaises(ValueError):
                board.review(self.db,"author","accepted")
        return 0

    def execute(self):
        with patch("sys.stdin.read",return_value="change"):
            return coding.execute(self.db,self.args,self.fake,board.review)

    def test_fresh_revision_required(self):
        self.execute()
        self.assertEqual(self.file.read_text(),"a=2")
        self.file.write_text("a=3")
        with self.assertRaisesRegex(ValueError,"变化"):
            board.review(self.db,"author","accepted")
        self.file.write_text("a=2")
        board.review(self.db,"author","accepted")
        self.assertNotIn(str(self.root),json.dumps(board.history(self.db)))

    def test_reviewer_cannot_be_author(self):
        self.execute()
        with self.db:
            self.db.execute("UPDATE code_reviews SET reviewer=author")
        with self.assertRaises(ValueError):
            board.review(self.db,"author","accepted")

    def test_rejected_is_not_written(self):
        self.verdict="fail"
        with self.assertRaisesRegex(ValueError,"审核未通过"):
            self.execute()
        self.assertEqual(self.file.read_text(),"a=1")
        with self.assertRaises(ValueError):
            board.review(self.db,"author","accepted")

        author, reviewer = board.history(self.db)
        self.assertEqual(author["events"][-1]["kind"], "rejected")
        self.assertNotIn("failure", author["events"][-1])
        self.assertEqual(reviewer["events"][-1]["kind"], "accepted")

    def test_blocked_review_does_not_penalize_author(self):
        self.verdict = "invalid"
        with self.assertRaisesRegex(ValueError, "审核结论无效"):
            self.execute()
        author, reviewer = board.history(self.db)
        self.assertEqual(author["events"][-1]["failure"]["code"], "review_blocked")
        self.assertNotIn("failure", reviewer["events"][-1])
        self.assertEqual(self.file.read_text(), "a=1")

    def test_unavailable_test_runner_is_integration_failure(self):
        self.args.check = [str(self.root / "missing-command")]
        with self.assertRaises(FileNotFoundError):
            self.execute()
        author, reviewer = board.history(self.db)
        self.assertEqual(author["events"][-1]["failure"]["code"], "integration")
        self.assertEqual(reviewer["events"][-1]["kind"], "accepted")

    def test_check_does_not_inherit_credentials(self):
        self.args.check = [sys.executable, "-c", "import os; assert 'ANTHROPIC_AUTH_TOKEN' not in os.environ"]
        with patch.dict("os.environ", ANTHROPIC_AUTH_TOKEN="fixture"):
            self.execute()

    def test_failed_test_blocks_acceptance(self):
        self.args.check=[sys.executable,"-c","raise SystemExit(1)"]
        with self.assertRaisesRegex(ValueError,"测试未通过"):
            self.execute()
        with self.assertRaises(ValueError):
            board.review(self.db,"author","accepted")

    def test_patch_scope(self):
        for name,old,new in [("../a","1","2"),("a","1","2"),("a","11","11"),("a","11","\0")]:
            with self.assertRaises(ValueError):
                coding.propose({"a":"11"},dict(edits=[dict(file=name,old=old,new=new)]))
