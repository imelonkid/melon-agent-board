"""Unit tests for delegation.decision.rules."""
import copy
import json
import unittest

from delegation.decision.rules import decide, matches


def _sample_policy():
    return {
        "modes": [
            {"when": {"D": {"gte": 3}, "I": {"gte": 3}}, "value": "modules"},
            {"otherwise": "joint"},
        ],
        "steps": [
            {"id": "s1", "role": "r_a", "when": {"P": {"gte": 2}}},
            {"id": "s2", "role": "r_b", "any": [{"C": {"gte": 3}}, {"R": {"gte": 3}}]},
            {
                "id": "s3",
                "expand": True,
                "select": [
                    {"when": {"C": {"lte": 1}, "R": {"lte": 1}}, "role": "r_small"},
                    {"otherwise": "r_std"},
                ],
            },
            {"id": "s4", "role": "r_check", "independent_of": ["s1", "s3"]},
            {"id": "s5", "role": "r_done"},
        ],
    }


def _scores(**overrides):
    base = {"C": 2, "D": 2, "I": 2, "R": 2, "P": 2, "T": 2}
    base.update(overrides)
    return base


class ScoreRulesTest(unittest.TestCase):
    def test_decide_modules_and_trace_serializable(self):
        scores = _scores(C=3, D=4, I=3, R=2, P=4, T=3)
        policy = _sample_policy()
        scores_before = copy.deepcopy(scores)
        policy_before = copy.deepcopy(policy)

        result = decide(scores, policy)

        self.assertEqual(set(result.keys()), {"mode", "steps", "trace"})
        self.assertEqual(result["mode"], "modules")
        self.assertEqual(
            result["steps"],
            [
                {"id": "s1", "role": "r_a", "expand": False, "independent_of": []},
                {"id": "s2", "role": "r_b", "expand": False, "independent_of": []},
                {"id": "s3", "role": "r_std", "expand": True, "independent_of": []},
                {"id": "s4", "role": "r_check", "expand": False, "independent_of": ["s1", "s3"]},
                {"id": "s5", "role": "r_done", "expand": False, "independent_of": []},
            ],
        )
        self.assertEqual(json.loads(json.dumps(result, ensure_ascii=False)), result)
        self.assertEqual(result, decide(scores, policy))
        self.assertEqual(scores, scores_before)
        self.assertEqual(policy, policy_before)

    def test_decide_joint_filters_ungenerated_independent_of(self):
        scores = _scores(C=1, D=2, I=4, R=1, P=1, T=0)
        result = decide(scores, _sample_policy())

        self.assertEqual(result["mode"], "joint")
        self.assertEqual(
            result["steps"],
            [
                {"id": "s3", "role": "r_small", "expand": True, "independent_of": []},
                {"id": "s4", "role": "r_check", "expand": False, "independent_of": ["s3"]},
                {"id": "s5", "role": "r_done", "expand": False, "independent_of": []},
            ],
        )
        by_id = {item["id"]: item for item in result["trace"]["steps"]}
        self.assertFalse(by_id["s1"]["included"])
        self.assertFalse(by_id["s2"]["included"])
        self.assertEqual(by_id["s4"]["dropped_independent_of"], ["s1"])

    def test_ordered_first_match_in_modes_and_select(self):
        policy = {
            "modes": [
                {"when": {"D": {"gte": 2}}, "value": "modules"},
                {"when": {"D": {"gte": 1}}, "value": "joint"},
                {"otherwise": "joint"},
            ],
            "steps": [
                {
                    "id": "work",
                    "select": [
                        {"when": {"C": {"lte": 3}}, "role": "first"},
                        {"when": {"C": {"lte": 4}}, "role": "second"},
                        {"otherwise": "fallback"},
                    ],
                }
            ],
        }
        result = decide(_scores(C=2, D=3), policy)
        self.assertEqual(result["mode"], "modules")
        self.assertEqual(result["steps"][0]["role"], "first")
        self.assertEqual(result["trace"]["mode"]["branch"], 0)
        self.assertEqual(result["trace"]["steps"][0]["role"]["branch"], 0)

    def test_matches_and_bounds(self):
        self.assertTrue(matches(_scores(C=0, T=4), {"C": {"gte": 0, "lte": 0}, "T": {"gte": 4, "lte": 4}}))
        self.assertTrue(matches(_scores(C=2, R=1), {"C": {"gte": 1, "lte": 3}, "R": {"lte": 1}}))
        self.assertFalse(matches(_scores(C=4, R=1), {"C": {"gte": 1, "lte": 3}, "R": {"lte": 1}}))

        for bad_when in (
            {},
            {"X": {"gte": 1}},
            {"C": {}},
            {"C": {"gt": 1}},
            {"C": {"eq": 2}},
            {"C": {"gte": True}},
            {"C": {"gte": -1}},
            {"C": {"lte": 5}},
        ):
            with self.subTest(bad_when=bad_when):
                with self.assertRaises(ValueError):
                    matches(_scores(), bad_when)

    def test_invalid_scores_rejected(self):
        bad_cases = [
            None,
            [],
            {"C": 1, "D": 1, "I": 1, "R": 1, "P": 1},
            {**_scores(), "X": 1},
            _scores(C=True),
            _scores(D=False),
            _scores(I=1.0),
            _scores(R="2"),
            _scores(P=-1),
            _scores(T=5),
        ]
        policy = {"modes": [{"otherwise": "joint"}], "steps": []}
        for bad in bad_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    decide(bad, policy)
                with self.assertRaises(ValueError):
                    matches(bad, {"C": {"gte": 0}})

    def test_unmatched_branches_are_still_validated(self):
        scores = _scores(C=4, D=4, I=4, R=4, P=0, T=0)
        invalid_policies = [
            {
                "modes": [
                    {"when": {"D": {"gte": 0}}, "value": "modules"},
                    {"when": {"X": {"gte": 1}}, "value": "joint"},
                    {"otherwise": "joint"},
                ],
                "steps": [],
            },
            {
                "modes": [
                    {"when": {"D": {"gte": 0}}, "value": "modules"},
                    {"otherwise": "invalid_mode"},
                ],
                "steps": [],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {
                        "id": "a",
                        "select": [
                            {"when": {"C": {"gte": 0}}, "role": "ok"},
                            {"when": {"C": {"gt": 1}}, "role": "bad_op"},
                            {"otherwise": "fb"},
                        ],
                    }
                ],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {
                        "id": "a",
                        "role": "ok",
                        "any": [{"C": {"gte": 0}}, {"R": {"lte": 5}}],
                    }
                ],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {
                        "id": "skipped",
                        "role": "r",
                        "when": {"P": {"gte": 4}},
                        "independent_of": ["missing"],
                    }
                ],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {
                        "id": "skipped",
                        "role": "r",
                        "when": {"P": {"gte": 4}},
                        "expand": 1,
                    }
                ],
            },
        ]
        for policy in invalid_policies:
            with self.subTest(policy=policy):
                with self.assertRaises(ValueError):
                    decide(scores, policy)

    def test_policy_structure_duplicate_ids_and_bad_references(self):
        scores = _scores()
        invalid_policies = [
            {"modes": [{"otherwise": "joint"}], "steps": [], "bindings": {}},
            {"modes": [], "steps": []},
            {"modes": [{"when": {"D": {"gte": 1}}, "value": "modules"}], "steps": []},
            {
                "modes": [{"otherwise": "joint"}, {"otherwise": "modules"}],
                "steps": [],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {"id": "dup", "role": "a"},
                    {"id": "dup", "role": "b"},
                ],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [{"id": "self_ref", "role": "a", "independent_of": ["self_ref"]}],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {"id": "first", "role": "a", "independent_of": ["second"]},
                    {"id": "second", "role": "b"},
                ],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {"id": "first", "role": "a"},
                    {"id": "second", "role": "b", "independent_of": ["first", "first"]},
                ],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {
                        "id": "both_roles",
                        "role": "a",
                        "select": [{"otherwise": "b"}],
                    }
                ],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [{"id": "no_role"}],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [
                    {
                        "id": "both_conds",
                        "role": "a",
                        "when": {"C": {"gte": 1}},
                        "any": [{"D": {"gte": 1}}],
                    }
                ],
            },
            {
                "modes": [{"otherwise": "joint"}],
                "steps": [{"id": "extra", "role": "a", "model": "x"}],
            },
        ]
        for policy in invalid_policies:
            with self.subTest(policy=policy):
                with self.assertRaises(ValueError):
                    decide(scores, policy)


if __name__ == "__main__":
    unittest.main()
