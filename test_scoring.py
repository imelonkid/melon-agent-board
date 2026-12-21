import unittest

from analytics import worker
from scoring import assess, filter_reports, rankings


def run(name, *kinds, model="A", **extras):
    events = [dict(kind=kind, at="2026-01-01T00:00:00Z") for kind in kinds]
    if model:
        events[0]["selected_model"] = model
    return dict(task="task", work="work", run=name, events=events, **extras)


def report(scores, *rework):
    return dict(category="docs", strategy="verify", reason="tested", quality=90, speed=80,
                scores=scores, rework_runs=list(rework))


class DeliveryTests(unittest.TestCase):
    def test_only_reviewed_deliveries_score_and_rework(self):
        runs = [run("bad", "failed"), run("bad2", "unknown"),
                run("ok", "submitted", "rejected"), run("retry", "submitted", "accepted")]
        scores = dict(bad=0, bad2=0, ok=45, retry=95)
        legacy = assess(runs, report(scores, "bad2", "ok", "retry"))
        current = assess(runs, report(dict(ok=45, retry=95), "retry"))
        self.assertEqual(legacy, current)
        self.assertEqual(current["rework_runs"], ["retry"])
        self.assertEqual(current["parts"]["rework"], 75)
        runs[0]["assessment"] = current
        row, = rankings(runs)
        self.assertEqual((row["samples"], row["score"]), (1, 70))
        with self.assertRaises(ValueError):
            assess(runs, report(dict(ok=45)))
        with self.assertRaises(ValueError):
            assess(runs, report(dict(scores, bogus=1)))

    def test_old_reports_filtered_without_mutating_input(self):
        runs = [run("1", "failed"), run("2", "submitted", "rejected", takeover={"reason": "lead"}),
                run("3", "accepted"), run("4", "submitted", "accepted"),
                run("5", "submitted", "rejected")]
        runs[3]["events"][0]["timeout"] = {"reason": "idle"}
        runs[4]["events"][-1]["failure"] = {"code": "protocol"}
        old = dict(report({r["run"]: 1 for r in runs}, "2", "4"),
                   score=25, parts=dict(quality=1, speed=2, rework=50), version=1)
        runs[0]["assessment"] = old
        self.assertEqual(rankings(runs), [])
        summary = filter_reports(runs)[0]["assessment"]
        self.assertEqual(summary["scores"], {})
        self.assertEqual(summary["rework_runs"], [])
        self.assertIsNone(summary["score"])
        self.assertEqual(len(old["scores"]), 5)
        self.assertEqual(old["parts"]["rework"], 50)

    def test_missing_or_conflicting_model_never_inferred_from_request(self):
        runs = [run("1", "submitted", "accepted", model=None, route={"requested": "B"}),
                run("2", "submitted", "accepted")]
        runs[1]["events"][-1]["selected_model"] = "B"
        runs[0]["assessment"] = assess(runs, report({"1": 70, "2": 90}))
        self.assertFalse(rankings(runs))

    def test_failures_and_takeovers_count_for_stability_only(self):
        runs = [run("1", "failed"), run("2", "unknown"),
                run("3", "submitted", "rejected", takeover={"reason": "lead"})]
        runs[0]["events"][-1]["failure"] = {"code": "protocol"}
        runs[0]["assessment"] = assess(runs, report({}))
        self.assertIsNone(runs[0]["assessment"]["score"])
        stats = worker.metrics(runs, [])
        self.assertEqual(stats["models"], [])
        counts = stats["engines"]["Antigravity"]
        self.assertEqual(counts["delivered"], 0)
        self.assertEqual(counts["takeovers"], 1)
        self.assertEqual(counts["failures"], {"protocol": 1, "unknown": 1})


def timed(task, reason=None, *, engine="Codex", stage="review", **fields):
    policy = dict(idle_seconds=300, max_seconds=600, profile="review", version=2)
    policy.update(fields)
    if reason:
        policy["reason"] = reason
    event = dict(kind="failed" if reason else "submitted", timeout=policy)
    return dict(task=task, engine=engine, route={"stage": stage}, events=[event])


class TimeoutTests(unittest.TestCase):
    def groups(self, *runs):
        return worker.metrics(runs, [])["timeoutGroups"]

    def test_timeout_requires_independent_evidence_and_bounded_increment(self):
        runs = [timed("a", "idle", grace_seconds=210), timed("a", "idle", grace_seconds=210),
                timed("b", "idle", grace_seconds=210)]
        group, = self.groups(*runs)
        self.assertEqual(group["samples"], 2)
        self.assertIsNone(group["suggestion"])
        group, = self.groups(*runs, timed("c", grace_seconds=210))
        self.assertEqual(group["tasks"], ["a", "b"])
        self.assertEqual(group["suggestion"], {"field": "idle", "from": 300, "to": 390})

    def test_limit_tie_and_timeout_rate_use_union_of_tasks(self):
        runs = [timed("a", "limit"), timed("a", "idle"), timed("b", "limit"), timed("c")]
        group, = self.groups(*runs)
        self.assertEqual((group["samples"], group["timeouts"], group["idle"], group["limit"]),
                         (3, 2, 1, 2))
        self.assertEqual(group["suggestion"]["field"], "limit")
        self.assertEqual(group["suggestion"]["to"], 900)
        group, = self.groups(*runs, *(timed(str(i)) for i in range(4)))
        self.assertIsNone(group["suggestion"])

    def test_fixed_missing_stage_and_manual_extensions_never_tune(self):
        for options in (dict(mode="fixed"), dict(max_seconds=300), dict(stage=None), dict(stage="unknown"),
                        dict(max_seconds=86400)):
            group, = self.groups(*(timed(t, "limit", **options) for t in "abc"))
            self.assertIsNone(group["suggestion"])
        self.assertEqual(self.groups(timed("a", "limit", extra_seconds=300), timed("b", "stopped")), [])

    def test_dynamic_equal_bounds_use_explicit_mode(self):
        group, = self.groups(*(timed(t, "limit", mode="dynamic", max_seconds=300) for t in "abc"))
        self.assertFalse(group["fixed"])
        self.assertEqual(group["suggestion"]["field"], "limit")

    def test_policy_versions_stages_and_engines_do_not_mix(self):
        groups = self.groups(timed("a", "idle"), timed("b", "idle"), timed("c", "idle", version=3),
                             timed("d", "idle", stage="design"), timed("e", "idle", engine="Antigravity"),
                             timed("f", "idle", idle_seconds=360))
        self.assertEqual(len(groups), 5)
        self.assertTrue(all(g["suggestion"] is None for g in groups))
