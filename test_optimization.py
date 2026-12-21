import copy
import unittest

from optimization import recommend


class RecommendTests(unittest.TestCase):
    def test_deduplication_and_tie_prefers_limit(self) -> None:
        profiles = {"default": {"idle": 10, "limit": 30, "grace": 2}}
        rows = [
            {"task": "t1", "profile": "default", "version": 1, "reason": "idle"},
            {"task": "t1", "profile": "default", "version": 1, "reason": "idle"},
            {"task": "t1", "profile": "default", "version": 1, "reason": ""},
            {"task": "t2", "profile": "default", "version": 1, "reason": "limit"},
            {"task": "t3", "profile": "default", "version": 1, "reason": ""},
            {"task": "t3", "profile": "default", "version": 1, "reason": ""},
        ]
        self.assertEqual(
            recommend(rows, profiles, 1),
            [
                {
                    "profile": "default",
                    "field": "limit",
                    "value": 35,
                    "total": 3,
                    "count": 2,
                    "tasks": ["t1", "t2"],
                }
            ],
        )

    def test_deduplication_same_task_with_both_reasons(self) -> None:
        profiles = {"p": {"idle": 10, "limit": 30, "grace": 2}}
        rows = [
            {"task": "t2", "profile": "p", "version": 1, "reason": "idle"},
            {"task": "t1", "profile": "p", "version": 1, "reason": "idle"},
            {"task": "t1", "profile": "p", "version": 1, "reason": "limit"},
            {"task": "t3", "profile": "p", "version": 1, "reason": ""},
        ]
        self.assertEqual(
            recommend(rows, profiles, 1),
            [
                {
                    "profile": "p",
                    "field": "idle",
                    "value": 12,
                    "total": 3,
                    "count": 2,
                    "tasks": ["t1", "t2"],
                }
            ],
        )

    def test_thresholds_min_tasks_min_timeouts_and_ratio(self) -> None:
        profiles = {
            "too_few_tasks": {"idle": 5, "limit": 20, "grace": 2},
            "too_few_timeouts": {"idle": 5, "limit": 20, "grace": 2},
            "below_ratio": {"idle": 5, "limit": 20, "grace": 2},
            "exact_ratio": {"idle": 5, "limit": 20, "grace": 2},
        }
        rows = [
            # 2 distinct tasks, 2 timeouts (repeated rounds still only 2 tasks)
            {"task": "a1", "profile": "too_few_tasks", "version": 1, "reason": "idle"},
            {"task": "a1", "profile": "too_few_tasks", "version": 1, "reason": "idle"},
            {"task": "a2", "profile": "too_few_tasks", "version": 1, "reason": "idle"},
            # 3 distinct tasks, 1 timed-out task (33.3% but count < 2)
            {"task": "b1", "profile": "too_few_timeouts", "version": 1, "reason": "limit"},
            {"task": "b1", "profile": "too_few_timeouts", "version": 1, "reason": "limit"},
            {"task": "b2", "profile": "too_few_timeouts", "version": 1, "reason": ""},
            {"task": "b3", "profile": "too_few_timeouts", "version": 1, "reason": ""},
            # 7 distinct tasks, 2 timeouts (28.57% < 30%)
            {"task": "c1", "profile": "below_ratio", "version": 1, "reason": "idle"},
            {"task": "c2", "profile": "below_ratio", "version": 1, "reason": "idle"},
            *[
                {"task": f"c{i}", "profile": "below_ratio", "version": 1, "reason": ""}
                for i in range(3, 8)
            ],
            # 10 distinct tasks, 3 timeouts (exact 30%)
            {"task": "d1", "profile": "exact_ratio", "version": 1, "reason": "idle"},
            {"task": "d2", "profile": "exact_ratio", "version": 1, "reason": "idle"},
            {"task": "d3", "profile": "exact_ratio", "version": 1, "reason": "limit"},
            *[
                {"task": f"d{i}", "profile": "exact_ratio", "version": 1, "reason": ""}
                for i in range(4, 11)
            ],
        ]
        self.assertEqual(
            recommend(rows, profiles, 1),
            [
                {
                    "profile": "exact_ratio",
                    "field": "idle",
                    "value": 7,
                    "total": 10,
                    "count": 3,
                    "tasks": ["d1", "d2", "d3"],
                }
            ],
        )

    def test_boundaries_idle_cap_and_limit_cap_and_no_growth_skip(self) -> None:
        profiles = {
            "idle_clamped": {"idle": 17, "limit": 20, "grace": 2},
            "idle_at_cap": {"idle": 18, "limit": 20, "grace": 2},
            "idle_over_cap": {"idle": 19, "limit": 20, "grace": 2},
            "limit_clamped": {"idle": 60, "limit": 1437, "grace": 5},
            "limit_at_cap": {"idle": 60, "limit": 1440, "grace": 5},
        }
        rows = []
        for name in ("idle_clamped", "idle_at_cap", "idle_over_cap"):
            rows.extend(
                [
                    {"task": "t1", "profile": name, "version": 2, "reason": "idle"},
                    {"task": "t2", "profile": name, "version": 2, "reason": "idle"},
                    {"task": "t3", "profile": name, "version": 2, "reason": ""},
                ]
            )
        for name in ("limit_clamped", "limit_at_cap"):
            rows.extend(
                [
                    {"task": "t1", "profile": name, "version": 2, "reason": "limit"},
                    {"task": "t2", "profile": name, "version": 2, "reason": "limit"},
                    {"task": "t3", "profile": name, "version": 2, "reason": ""},
                ]
            )

        self.assertEqual(
            recommend(rows, profiles, 2),
            [
                {
                    "profile": "idle_clamped",
                    "field": "idle",
                    "value": 18,
                    "total": 3,
                    "count": 2,
                    "tasks": ["t1", "t2"],
                },
                {
                    "profile": "limit_clamped",
                    "field": "limit",
                    "value": 1440,
                    "total": 3,
                    "count": 2,
                    "tasks": ["t1", "t2"],
                },
            ],
        )

    def test_version_filtering_unknown_profile_and_immutability(self) -> None:
        profiles = {"fast": {"idle": 8, "limit": 25, "grace": 3}}
        rows = [
            # version 1: 3 tasks, 2 idle timeouts
            {"task": "v1_a", "profile": "fast", "version": 1, "reason": "idle"},
            {"task": "v1_b", "profile": "fast", "version": 1, "reason": "idle"},
            {"task": "v1_c", "profile": "fast", "version": 1, "reason": ""},
            # version 2: only 2 tasks -> should not trigger when querying version 2
            {"task": "v2_a", "profile": "fast", "version": 2, "reason": "limit"},
            {"task": "v2_b", "profile": "fast", "version": 2, "reason": "limit"},
            # unknown profile should be ignored
            {"task": "x1", "profile": "unknown", "version": 1, "reason": "limit"},
            {"task": "x2", "profile": "unknown", "version": 1, "reason": "limit"},
            {"task": "x3", "profile": "unknown", "version": 1, "reason": ""},
        ]
        rows_before = copy.deepcopy(rows)
        profiles_before = copy.deepcopy(profiles)

        self.assertEqual(recommend(rows, profiles, 2), [])
        result = recommend(rows, profiles, 1)
        self.assertEqual(
            result,
            [
                {
                    "profile": "fast",
                    "field": "idle",
                    "value": 10,
                    "total": 3,
                    "count": 2,
                    "tasks": ["v1_a", "v1_b"],
                }
            ],
        )
        self.assertEqual(
            set(result[0].keys()),
            {"profile", "field", "value", "total", "count", "tasks"},
        )
        self.assertEqual(rows, rows_before)
        self.assertEqual(profiles, profiles_before)


if __name__ == "__main__":
    unittest.main()
