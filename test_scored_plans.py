"""Scored plan integration with isolated policy and event databases."""
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import board
import routing
from delegation.decision import planning
from delegation.decision.rules import decide


ROOT = Path(__file__).resolve().parent


class ScoredPlans(unittest.TestCase):
    def setUp(self):
        self.policy = planning.load_policy(planning.DEFAULT_POLICY)
        self.data = json.loads((ROOT/"docs/examples/自然生态.json").read_text())
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name)/"board.db"
        self.path = board.policy_path(self.db).with_suffix(".routes.db")

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, str(ROOT/"board.py"), "--db", str(self.db),
                                 "task", "decide", "村庄", *args],
                                input=json.dumps(self.data), capture_output=True, text=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr

    def test_score_space(self):
        rules = self.policy["rules"]
        for values in itertools.product(range(5), repeat=6):
            scores = dict(zip("CDIRPT", values))
            result = decide(scores, rules)
            self.assertEqual(result["mode"] == "modules", scores["D"] >= 3 and scores["I"] >= 3)
            ids = [step["id"] for step in result["steps"]]
            self.assertEqual(ids[-2:], ["代码复核", "产品验收"])
            self.assertEqual("方案审核" in ids, scores["R"] >= 3)
            self.assertEqual("测试" in ids, scores["R"] >= 2 or scores["T"] >= 2)

    def test_preview_change_route_and_freeze(self):
        preview = self.cli()
        self.assertEqual(preview["resolved"]["测试"]["stage"], "unit")
        db = board.connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(board.decision.summary(db), [])
        with patch.dict(routing.CATALOG, agy=["model-x"]):
            base = routing.routes(self.path)
            routing.save(self.path, base, dict(base["routes"], complex="agy/model-x"))
        current = self.cli("--allow", "agy")
        self.assertEqual(preview["decision"], current["decision"])
        self.assertEqual(preview["works"], current["works"])
        self.assertEqual(current["resolved"]["开发-鸭群"]["model"], "model-x")
        self.assertEqual(current["resolved"]["测试"]["stage"], "implement")
        self.assertEqual(current["routeVersion"], 1)
        plan = self.cli("--allow", "agy", "--apply")["plan"]
        self.assertEqual(plan["assessment"], current)
        self.assertIn("base", self.cli("--allow", "agy", "--apply", success=False))
        self.assertEqual(board.decision.bound_stage(db, "村庄", "开发-鸭群"), "complex")
        for stage, model in [("implement","model-x"), ("complex","wrong")]:
            with self.assertRaisesRegex(ValueError, "评分计划"):
                board.append(db, ("村庄","开发-鸭群","bad"), "start", require_plan=True,
                             resolution=dict(engine="agy", stage=stage, model=model))
        self.assertEqual(board.history(db), [])
        with self.assertRaisesRegex(ValueError, "宿主"):
            board.decision.bound_stage(db, "村庄", "产品验收")
        with self.assertRaisesRegex(ValueError, "来源"):
            board.decision.update(db, "村庄", "handoff",
                                  dict(version=1, summary="代交", evidence="无"), "开发-鸭群")
        with self.assertRaisesRegex(ValueError, "交接"):
            board.decision.update(db, "村庄", "close", dict(version=1, summary="测试", evidence="无"))

    def test_module_roles_and_coverage(self):
        m = self.data["modules"]["飞鸟"]
        m.update(scores=dict(self.data["scores"], C=1, R=1), evidence=self.data["evidence"])
        preview = self.cli()
        self.assertEqual(preview["resolved"]["开发-飞鸟"]["stage"], "small")
        self.assertEqual(preview["resolved"]["开发-鸭群"]["stage"], "complex")
        del self.data["modules"]["鸭群"]
        self.assertIn("未分配", self.cli(success=False))

    def test_custom_roles_and_unavailable_candidates(self):
        self.policy["rules"]["steps"] = [{"id":"工作","role":"自定义","expand":True}]
        self.policy["bindings"] = {"自定义":[{"stage":"custom"}]}
        routes = dict(routes={"custom":"future/custom-model"}, lead=[], version=7)
        result = planning.prepare(self.data, self.policy, routes, ["future"])
        self.assertEqual(result["resolved"]["工作-鸭群"]["engine"], "future")
        blocked = planning.prepare(self.data, self.policy, routes, [])
        self.assertEqual(blocked["works"], result["works"])
        self.assertEqual(len(blocked["blocked"]), 3)
        with self.assertRaisesRegex(ValueError, "受阻"):
            planning.to_plan(blocked)

    def test_missing_scores_and_evidence(self):
        self.assertIn("受阻", self.cli("--apply", success=False))
        del self.data["evidence"]["R"]
        self.assertIn("依据", self.cli(success=False))
        self.data["scores"]["R"] = False
        self.cli(success=False)

    def test_controlled_role_needs_an_authorized_file_reviewer(self):
        self.data["scores"].update(C=1, D=0, I=0, R=1, P=0, T=0)
        self.assertIn("patch_review", self.cli("--allow", "claude")["blocked"]["开发"])
        result = self.cli("--allow", "claude", "--allow", "agy")
        self.assertEqual(result["resolved"]["开发"]["reviewRoute"],
                         routing.routes(self.path)["routes"]["patch_review"])

    def test_host_only_closure_and_custom_policy(self):
        self.policy["rules"]["modes"] = [{"otherwise": "joint"}]
        self.policy["rules"]["steps"] = [{"id": "体验", "role": "验收人"}]
        self.policy["bindings"] = {"验收人": [{"stage": "acceptance"}]}
        path = self.db.with_suffix(".json")
        path.write_text(json.dumps(self.policy))
        result = self.cli("--policy", str(path), "--apply")
        self.assertEqual(result["mode"], "direct")
        self.assertEqual(result["missing"], ["体验"])
        db = board.connect(self.db)
        self.addCleanup(db.close)
        receipt = dict(version=1, summary="演示验收", evidence="记录完整")
        board.decision.update(db, "村庄", "handoff", receipt.copy(), "体验")
        board.decision.update(db, "村庄", "close", receipt)
        self.assertTrue(board.decision.view(db, "村庄")["closed"])
        self.assertFalse(board.history(db))

    def test_extra_module_gate_and_joint_risk(self):
        m = self.data["modules"]["鸭群"]
        m.update(scores=dict(self.data["scores"], R=4), evidence=self.data["evidence"])
        works = self.cli()["works"]
        self.assertEqual(works["方案审核-鸭群"]["criteria"], ["避让"])
        self.assertNotIn("方案审核-飞鸟", works)
        self.assertEqual(works["方案审核-鸭群"]["independent_of"], ["技术方案"])
        self.assertIn("开发-鸭群", works["代码复核"]["independent_of"])
        self.data["scores"].update(D=1, C=1, R=1)
        merged = self.cli()
        self.assertIn("方案审核", merged["works"])
        self.assertEqual(merged["resolved"]["开发"]["stage"], "complex")

    def test_patch_reviewer_drift_rejected_before_author_start(self):
        result = self.cli("--apply", "--allow", "agy", "--allow", "claude")
        target = result["plan"]["assessment"]["resolved"]["测试"]
        db = board.connect(self.db)
        self.addCleanup(db.close)
        binding = dict(stage=target["stage"], engine=target["engine"], model=target["model"])
        with self.assertRaisesRegex(ValueError, "受控审核"):
            board.append(db, ("村庄", "测试", "author"), "start", resolution=binding,
                         internal={"role":"author", "reviewRoute":"other/model"}, require_plan=True)
        self.assertEqual(board.history(db), [])
        self.assertFalse(db.execute("SELECT * FROM task_run_links").fetchall())

    def test_native_source_follows_host_policy_and_explicit_authorization(self):
        self.policy["rules"]["modes"] = [{"otherwise": "joint"}]
        self.policy["rules"]["steps"] = [{"id": "样本", "role": "检查人"}]
        self.policy["bindings"] = {"检查人": [{"stage": "acceptance", "source": "native"}]}
        path = self.db.with_suffix(".json")
        path.write_text(json.dumps(self.policy))
        self.assertIn("授权", self.cli("--policy", str(path), "--apply", success=False))
        result = self.cli("--policy", str(path), "--allow", "native", "--apply")
        self.assertEqual(result["plan"]["assessment"]["resolved"]["样本"]["source"], "native")
        db = board.connect(self.db)
        self.addCleanup(db.close)
        receipt = dict(version=1, summary="检查", evidence="已核对")
        with self.assertRaisesRegex(ValueError, "来源"):
            board.decision.update(db, "村庄", "handoff", dict(receipt, source="lead"), "样本")
        handoff = dict(receipt, source="native", execution={"model": "observed-model", "reason": "自主报告"})
        board.decision.update(db, "村庄", "handoff", handoff, "样本")
        board.decision.update(db, "村庄", "close", receipt)
        self.assertEqual(board.decision.view(db, "村庄")["handoffs"][0]["execution"], handoff["execution"])
        self.assertFalse(board.history(db))

    def test_manual_plan_cannot_replace_scored_workflow(self):
        self.cli("--apply", "--allow", "agy")
        db = board.connect(self.db)
        self.addCleanup(db.close)
        with self.assertRaisesRegex(ValueError, "评分计划"):
            board.decision.update(db, "村庄", "plan", dict(
                base=1, goal="改走手工", reason="尝试跳过审核", choice="direct"))
        with self.assertRaisesRegex(ValueError, "前置分工"):
            board.decision.update(db, "村庄", "handoff", dict(
                version=1, source="lead", summary="无", evidence="无"), "产品验收")
        doc = board.decision.view(db, "村庄")
        self.assertEqual(doc["revision"], 1)
        self.assertFalse(doc["handoffs"])
