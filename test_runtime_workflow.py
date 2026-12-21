import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "delegation" / "workflow.py"
PHASES = {"design", "roadmap", "implement", "review", "accept", "rework", "escalate", "replan", "ready"}
REQ_KEYS = {"phase", "retries", "author", "rev", "next"}


def mkrev(tag: str, n: int = 40) -> str:
    return (hashlib.sha1 if n == 40 else hashlib.sha256)(tag.encode()).hexdigest()


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.proj, self.other = self.root / "proj", self.root / "other"
        for d in (self.proj, self.other):
            d.mkdir()
        self.state = self.root / "issue-1.json"

    def run_cli(self, action, *args, state=None, issue="ISS-1", cwd=None, ok=True):
        # 调用 workflow.py 并校验退出码与通用 JSON 字段
        cmd = [sys.executable, str(SCRIPT), "--state", str(state or self.state), "--issue", issue, action, *args]
        res = subprocess.run(cmd, cwd=cwd or self.proj, capture_output=True, text=True, check=False)
        if not ok:
            self.assertNotEqual(res.returncode, 0, cmd)
            return res
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(REQ_KEYS <= data.keys())
        self.assertIn(data["phase"], PHASES)
        return data

    def bootstrap(self, state=None, issue="ISS-1", by="carbon"):
        self.assertEqual(self.run_cli("start", state=state, issue=issue)["phase"], "design")
        self.assertEqual(self.run_cli("design", "--by", by, state=state, issue=issue)["phase"], "roadmap")
        d = self.run_cli("roadmap", state=state, issue=issue)
        self.assertEqual((d["phase"], d["retries"]), ("implement", 0))
        return d

    def fail_cycle(self, tag, by="neon", reviewer="codex", via="review"):
        r = mkrev(tag)
        self.assertEqual(self.run_cli("submit", "--by", by, "--rev", r)["phase"], "review")
        if via == "review":
            return self.run_cli("review", "--by", reviewer, "--rev", r, "--verdict", "fail")
        self.assertEqual(self.run_cli("review", "--by", reviewer, "--rev", r, "--verdict", "pass")["phase"], "accept")
        return self.run_cli("accept", "--by", "codex", "--rev", r, "--verdict", "fail")

    def test_happy_path_and_status_rev_check(self):
        # 正常流转至 ready，并验证 status 无 --rev 只读查看与 --rev 仅在 ready 生效
        self.assertEqual(self.run_cli("start")["phase"], "design")
        r1 = mkrev("v1")
        self.assertEqual(self.run_cli("status")["phase"], "design")
        self.run_cli("status", "--rev", r1, ok=False)
        self.assertEqual(self.run_cli("design", "--by", "carbon")["phase"], "roadmap")
        self.assertEqual(self.run_cli("status")["phase"], "roadmap")
        self.run_cli("status", "--rev", r1, ok=False)
        d = self.run_cli("roadmap")
        self.assertEqual((d["phase"], d["retries"]), ("implement", 0))
        self.assertEqual((d["next"]["action"], d["next"]["model"]), ("submit", "neon|claude"))
        self.assertEqual(self.run_cli("status")["phase"], "implement")
        self.run_cli("status", "--rev", r1, ok=False)
        d = self.run_cli("submit", "--by", "neon", "--rev", r1)
        self.assertEqual((d["phase"], d["author"], d["rev"]), ("review", "neon", r1))
        st = self.run_cli("status")
        self.assertEqual((st["phase"], st["retries"], st["rev"]), ("review", 0, r1))
        self.run_cli("status", "--rev", r1, ok=False)
        self.run_cli("status", "--rev", mkrev("other"), ok=False)
        self.assertEqual(self.run_cli("review", "--by", "codex", "--rev", r1, "--verdict", "pass")["phase"], "accept")
        self.assertEqual(self.run_cli("status")["phase"], "accept")
        self.run_cli("status", "--rev", r1, ok=False)
        d = self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "pass")
        self.assertEqual((d["phase"], d["retries"], d["rev"]), ("ready", 0, r1))
        self.assertEqual(self.run_cli("status")["phase"], "ready")
        self.assertEqual(self.run_cli("status", "--rev", r1)["phase"], "ready")
        self.run_cli("status", "--rev", mkrev("mismatch"), ok=False)

    def test_order_auth_and_duplicate_rev_guards(self):
        # 校验乱序、越权角色、非法摘要与重复提交拦截
        self.run_cli("start")
        self.run_cli("roadmap", ok=False)
        self.run_cli("submit", "--by", "neon", "--rev", mkrev("early"), ok=False)
        self.run_cli("design", "--by", "claude", ok=False)
        self.run_cli("design", "--by", "neon")
        self.run_cli("roadmap")
        for bad in ("not-hex", mkrev("up").upper(), "abcd" * 5):
            self.run_cli("submit", "--by", "neon", "--rev", bad, ok=False)
        for role in ("carbon", "codex"):
            self.run_cli("submit", "--by", role, "--rev", mkrev(role), ok=False)
        r1, r2 = mkrev("s1", 64), mkrev("s2", 64)
        self.assertEqual(self.run_cli("submit", "--by", "neon", "--rev", r1)["phase"], "review")
        self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "pass", ok=False)
        self.run_cli("review", "--by", "neon", "--rev", r1, "--verdict", "pass", ok=False)
        self.run_cli("review", "--by", "codex", "--rev", r2, "--verdict", "pass", ok=False)
        self.assertEqual(self.run_cli("review", "--by", "codex", "--rev", r1, "--verdict", "fail")["retries"], 0)
        self.run_cli("submit", "--by", "neon", "--rev", r1, ok=False)
        self.run_cli("submit", "--by", "carbon", "--rev", r2, ok=False)
        self.run_cli("submit", "--by", "neon", "--rev", r2)
        self.run_cli("review", "--by", "codex", "--rev", r2, "--verdict", "pass")
        self.run_cli("accept", "--by", "neon", "--rev", r2, "--verdict", "pass", ok=False)
        self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "pass", ok=False)

    def test_retries_escalate_and_codex_review(self):
        # 失败计数 0/1/2 后升级由 codex 接手，拒绝 neon/carbon，codex 修复必须由 neon 审查
        self.bootstrap()
        self.assertEqual((self.fail_cycle("i0")["phase"], self.run_cli("status")["retries"]), ("rework", 0))
        d1 = self.fail_cycle("i1", via="accept")
        self.assertEqual((d1["phase"], d1["retries"]), ("rework", 1))
        self.assertEqual((d1["next"]["action"], d1["next"]["model"]), ("submit", "neon|claude"))
        d2 = self.fail_cycle("i2", via="review")
        self.assertEqual((d2["phase"], d2["retries"]), ("escalate", 2))
        self.assertEqual((d2["next"]["action"], d2["next"]["model"]), ("submit", "codex"))
        self.assertNotIn("carbon", d2["next"]["note"].lower())
        self.assertNotIn("claude", d2["next"]["note"].lower())
        for role in ("neon", "carbon", "claude"):
            self.run_cli("submit", "--by", role, "--rev", mkrev(f"{role}-esc"), ok=False)
        r4 = mkrev("codex-fix")
        d4 = self.run_cli("submit", "--by", "codex", "--rev", r4)
        self.assertEqual((d4["phase"], d4["author"]), ("review", "codex"))
        self.assertEqual((d4["next"]["action"], d4["next"]["model"]), ("review", "neon"))
        self.run_cli("review", "--by", "codex", "--rev", r4, "--verdict", "pass", ok=False)
        self.assertEqual(self.run_cli("review", "--by", "neon", "--rev", r4, "--verdict", "pass")["phase"], "accept")
        self.assertEqual(self.run_cli("accept", "--by", "codex", "--rev", r4, "--verdict", "pass")["phase"], "ready")

    def test_escalation_failure_enters_replan(self):
        # 升级后拒绝 carbon，codex 修复由 neon 复审失败后进入 replan 终止态，不可继续循环
        self.bootstrap()
        for tag in ("r0", "r1", "r2"):
            d = self.fail_cycle(tag)
        self.assertEqual((d["phase"], d["next"]["action"], d["next"]["model"]), ("escalate", "submit", "codex"))
        self.run_cli("submit", "--by", "carbon", "--rev", mkrev("carbon-fix"), ok=False)
        rc = mkrev("codex-fix-fail")
        ds = self.run_cli("submit", "--by", "codex", "--rev", rc)
        self.assertEqual((ds["phase"], ds["author"], ds["next"]["action"], ds["next"]["model"]), ("review", "codex", "review", "neon"))
        self.run_cli("review", "--by", "codex", "--rev", rc, "--verdict", "fail", ok=False)
        self.assertEqual(self.run_cli("review", "--by", "neon", "--rev", rc, "--verdict", "fail")["phase"], "replan")
        for role in ("neon", "carbon", "codex", "claude"):
            self.run_cli("submit", "--by", role, "--rev", mkrev(f"end-{role}"), ok=False)
        self.assertEqual(self.run_cli("status")["phase"], "replan")

    def test_persistence_cwd_isolation_and_hygiene(self):
        # 校验防覆盖、同 cwd 绑定、跨问题隔离与不记录私密绝对路径
        self.bootstrap()
        self.run_cli("start", ok=False)
        self.run_cli("status", issue="ISS-OTHER", ok=False)
        self.run_cli("status", cwd=self.other, ok=False)
        state2 = self.root / "issue-2.json"
        self.assertEqual(self.run_cli("start", state=state2, issue="ISS-2")["phase"], "design")
        self.assertEqual(self.run_cli("status")["phase"], "implement")
        raw = self.state.read_text(encoding="utf-8")
        self.assertNotIn(str(self.proj), raw)
        self.assertNotIn(str(self.proj.resolve()), raw)

    def test_recheck_from_ready_and_cross_review(self):
        # 仅 ready 可由任一作者发起新摘要 recheck，codex 版须 neon 审，neon/carbon 版须 codex 审，均由 codex 验回 ready
        self.bootstrap()
        r1, r2 = mkrev("rc-v1"), mkrev("rc-v2")
        self.run_cli("recheck", "--by", "codex", "--rev", r2, ok=False)
        self.assertEqual(self.run_cli("submit", "--by", "neon", "--rev", r1)["phase"], "review")
        self.run_cli("recheck", "--by", "codex", "--rev", r2, ok=False)
        self.assertEqual(self.run_cli("review", "--by", "codex", "--rev", r1, "--verdict", "pass")["phase"], "accept")
        self.run_cli("recheck", "--by", "codex", "--rev", r2, ok=False)
        self.assertEqual(self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "pass")["phase"], "ready")
        self.run_cli("recheck", "--by", "codex", "--rev", r1, ok=False)
        d = self.run_cli("recheck", "--by", "codex", "--rev", r2)
        self.assertEqual((d["phase"], d["author"], d["rev"]), ("review", "codex", r2))
        self.run_cli("status", "--rev", r1, ok=False)
        self.run_cli("status", "--rev", r2, ok=False)
        for role in ("codex", "carbon"):
            self.run_cli("review", "--by", role, "--rev", r2, "--verdict", "pass", ok=False)
        self.assertEqual(self.run_cli("review", "--by", "neon", "--rev", r2, "--verdict", "pass")["phase"], "accept")
        self.run_cli("status", "--rev", r2, ok=False)
        for role in ("neon", "carbon"):
            self.run_cli("accept", "--by", role, "--rev", r2, "--verdict", "pass", ok=False)
        self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "pass", ok=False)
        d = self.run_cli("accept", "--by", "codex", "--rev", r2, "--verdict", "pass")
        self.assertEqual((d["phase"], d["rev"]), ("ready", r2))
        self.assertEqual(self.run_cli("status", "--rev", r2)["phase"], "ready")
        self.run_cli("status", "--rev", r1, ok=False)
        for old in (r1, r2):
            self.run_cli("recheck", "--by", "codex", "--rev", old, ok=False)
        for author, tag in (("neon", "rc-neon"), ("carbon", "rc-carbon")):
            rev = mkrev(tag)
            d = self.run_cli("recheck", "--by", author, "--rev", rev)
            self.assertEqual((d["phase"], d["author"], d["rev"]), ("review", author, rev))
            self.assertEqual((d["next"]["action"], d["next"]["model"]), ("review", "codex"))
            for role in ("neon", "carbon", "claude"):
                self.run_cli("review", "--by", role, "--rev", rev, "--verdict", "pass", ok=False)
            self.assertEqual(self.run_cli("review", "--by", "codex", "--rev", rev, "--verdict", "pass")["phase"], "accept")
            d = self.run_cli("accept", "--by", "codex", "--rev", rev, "--verdict", "pass")
            self.assertEqual((d["phase"], d["rev"]), ("ready", rev))
            self.assertEqual(self.run_cli("status", "--rev", rev)["phase"], "ready")
        rc_claude = mkrev("rc-claude")
        d = self.run_cli("recheck", "--by", "claude", "--rev", rc_claude)
        self.assertEqual((d["phase"], d["author"], d["rev"]), ("review", "claude", rc_claude))
        self.assertEqual((d["next"]["action"], d["next"]["model"]), ("review", "neon"))
        for role in ("claude", "codex", "carbon"):
            self.run_cli("review", "--by", role, "--rev", rc_claude, "--verdict", "pass", ok=False)
        self.assertEqual(self.run_cli("review", "--by", "neon", "--rev", rc_claude, "--verdict", "pass")["phase"], "accept")
        for role in ("claude", "neon", "carbon"):
            self.run_cli("accept", "--by", role, "--rev", rc_claude, "--verdict", "pass", ok=False)
        d = self.run_cli("accept", "--by", "codex", "--rev", rc_claude, "--verdict", "pass")
        self.assertEqual((d["phase"], d["rev"]), ("ready", rc_claude))
        self.assertEqual(self.run_cli("status", "--rev", rc_claude)["phase"], "ready")
        self.run_cli("status", "--rev", mkrev("rc-carbon"), ok=False)

    def test_claude_happy_path_and_independent_review(self):
        # claude 实现初版必须由 neon 独立审查、再由 codex 验收，禁止自审与错版本流转
        d0 = self.bootstrap()
        self.assertEqual((d0["next"]["action"], d0["next"]["model"]), ("submit", "neon|claude"))
        r1, r2 = mkrev("cl-v1", 64), mkrev("cl-v2", 64)
        self.run_cli("submit", "--by", "claude", "--rev", "bad-rev", ok=False)
        d = self.run_cli("submit", "--by", "claude", "--rev", r1)
        self.assertEqual((d["phase"], d["author"], d["rev"]), ("review", "claude", r1))
        self.assertEqual((d["next"]["action"], d["next"]["model"]), ("review", "neon"))
        self.run_cli("status", "--rev", r1, ok=False)
        for role in ("claude", "codex", "carbon"):
            self.run_cli("review", "--by", role, "--rev", r1, "--verdict", "pass", ok=False)
        self.run_cli("review", "--by", "neon", "--rev", r2, "--verdict", "pass", ok=False)
        self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "pass", ok=False)
        da = self.run_cli("review", "--by", "neon", "--rev", r1, "--verdict", "pass")
        self.assertEqual((da["phase"], da["next"]["action"], da["next"]["model"]), ("accept", "accept", "codex"))
        for role in ("claude", "neon", "carbon"):
            self.run_cli("accept", "--by", role, "--rev", r1, "--verdict", "pass", ok=False)
        self.run_cli("accept", "--by", "codex", "--rev", r2, "--verdict", "pass", ok=False)
        dr = self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "pass")
        self.assertEqual((dr["phase"], dr["author"], dr["rev"], dr["retries"]), ("ready", "claude", r1, 0))
        self.assertEqual(self.run_cli("status", "--rev", r1)["phase"], "ready")
        self.run_cli("status", "--rev", r2, ok=False)

    def test_claude_rework_and_two_round_escalation(self):
        # claude 初版与两轮普通返工失败后自动升级由 codex 接手，且遵循重复摘要约束
        self.bootstrap()
        r0 = mkrev("cl-r0")
        self.assertEqual(self.run_cli("submit", "--by", "claude", "--rev", r0)["phase"], "review")
        for role in ("claude", "codex"):
            self.run_cli("review", "--by", role, "--rev", r0, "--verdict", "fail", ok=False)
        d0 = self.run_cli("review", "--by", "neon", "--rev", r0, "--verdict", "fail")
        self.assertEqual((d0["phase"], d0["retries"]), ("rework", 0))
        self.assertEqual((d0["next"]["action"], d0["next"]["model"]), ("submit", "neon|claude"))
        for role in ("claude", "neon"):
            self.run_cli("submit", "--by", role, "--rev", r0, ok=False)
        d1 = self.fail_cycle("cl-r1", by="claude", reviewer="neon", via="accept")
        self.assertEqual((d1["phase"], d1["retries"]), ("rework", 1))
        self.assertEqual((d1["next"]["action"], d1["next"]["model"]), ("submit", "neon|claude"))
        d2 = self.fail_cycle("cl-r2", by="claude", reviewer="neon", via="review")
        self.assertEqual((d2["phase"], d2["retries"]), ("escalate", 2))
        self.assertEqual((d2["next"]["action"], d2["next"]["model"]), ("submit", "codex"))
        for role in ("claude", "neon", "carbon"):
            self.run_cli("submit", "--by", role, "--rev", mkrev(f"cl-esc-{role}"), ok=False)
        r3 = mkrev("cl-codex-fix")
        d3 = self.run_cli("submit", "--by", "codex", "--rev", r3)
        self.assertEqual((d3["phase"], d3["author"], d3["next"]["action"], d3["next"]["model"]), ("review", "codex", "review", "neon"))
        self.assertEqual(self.run_cli("review", "--by", "neon", "--rev", r3, "--verdict", "pass")["phase"], "accept")
        self.assertEqual(self.run_cli("accept", "--by", "codex", "--rev", r3, "--verdict", "pass")["phase"], "ready")
        self.assertEqual(self.run_cli("status", "--rev", r3)["phase"], "ready")

    def test_duplicate_noop_and_status_keep_retries(self):
        # 重复失败报告、无改动重复提交与受阻查询 status 均不得增加返工次数
        self.bootstrap()
        r0, r1 = mkrev("dup-0"), mkrev("dup-1")
        self.assertEqual(self.run_cli("submit", "--by", "neon", "--rev", r0)["phase"], "review")
        self.run_cli("review", "--by", "neon", "--rev", r0, "--verdict", "fail", ok=False)
        self.run_cli("review", "--by", "codex", "--rev", mkrev("wrong"), "--verdict", "fail", ok=False)
        self.run_cli("accept", "--by", "codex", "--rev", r0, "--verdict", "fail", ok=False)
        st = self.run_cli("status")
        self.assertEqual((st["phase"], st["retries"]), ("review", 0))
        d = self.run_cli("review", "--by", "codex", "--rev", r0, "--verdict", "fail")
        self.assertEqual((d["phase"], d["retries"]), ("rework", 0))
        self.run_cli("review", "--by", "codex", "--rev", r0, "--verdict", "fail", ok=False)
        self.run_cli("submit", "--by", "neon", "--rev", r0, ok=False)
        self.run_cli("status", "--rev", r0, ok=False)
        st = self.run_cli("status")
        self.assertEqual((st["phase"], st["retries"]), ("rework", 0))
        self.assertEqual(self.run_cli("submit", "--by", "neon", "--rev", r1)["phase"], "review")
        self.assertEqual(self.run_cli("review", "--by", "codex", "--rev", r1, "--verdict", "pass")["phase"], "accept")
        d = self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "fail")
        self.assertEqual((d["phase"], d["retries"]), ("rework", 1))
        self.run_cli("accept", "--by", "codex", "--rev", r1, "--verdict", "fail", ok=False)
        self.run_cli("submit", "--by", "neon", "--rev", r1, ok=False)
        self.run_cli("submit", "--by", "neon", "--rev", r0, ok=False)
        self.run_cli("status", "--rev", r1, ok=False)
        st = self.run_cli("status")
        self.assertEqual((st["phase"], st["retries"]), ("rework", 1))

    def test_reject_state_in_project_and_abs_issue(self):
        # 拒绝将状态文件放在项目目录内，且拒绝 --issue 传入绝对路径
        for bad_state in (self.proj / "state.json", self.proj / "nested" / "state.json", "state.json"):
            self.run_cli("start", state=bad_state, ok=False)
        self.assertFalse((self.proj / "state.json").exists())
        self.assertFalse((self.proj / "nested" / "state.json").exists())
        self.assertEqual(self.run_cli("start")["phase"], "design")
        copied = self.proj / "copied.json"
        copied.write_text(self.state.read_text(encoding="utf-8"), encoding="utf-8")
        self.run_cli("status", state=copied, ok=False)
        bad_state = self.root / "abs-issue.json"
        for bad_issue in ("/tmp/ISS-1", str(self.proj / "ISS-1")):
            self.run_cli("start", state=bad_state, issue=bad_issue, ok=False)
            self.run_cli("status", issue=bad_issue, ok=False)
        self.assertFalse(bad_state.exists())


if __name__ == "__main__":
    unittest.main()
