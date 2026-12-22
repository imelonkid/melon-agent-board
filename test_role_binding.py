"""Unit tests for delegation.decision.binding using fictional routes."""
import copy
import unittest
from unittest import mock


from delegation.decision import binding as binding_mod
from delegation.decision.binding import bind


def _fictional_routes(**overrides):
    data = {
        "version": 1,
        "lead": ["lead_takeover", "lead_accept"],
        "routes": {
            "lead_takeover": "host-engine/host-current",
            "lead_accept": "host-engine/host-current",
            "deep_build": "alpha-engine/alpha-pro",
            "std_build": "alpha-engine/alpha-std",
            "unit_check": "beta-engine/beta-fast",
            "peer_review": "alpha-engine/alpha-pro",
            "host_sub": "host-engine/host-sub-model",
            "empty_model": "alpha-engine/",
            "blank_target": "",
            "none_target": None,
        },
    }
    data.update(overrides)
    return data


class RoleBindingTests(unittest.TestCase):
    def test_ordered_rule_selection_and_purity(self):
        works = {
            "后端核心": {
                "role": "开发",
                "scores": {"C": 4, "D": 3, "I": 3, "R": 2, "P": 4, "T": 3},
                "extra": "ignored",
            },
            "简单脚本": {
                "role": "开发",
                "scores": {"C": 2, "D": 1, "I": 1, "R": 1, "P": 2, "T": 2},
            },
            "回归验证": {
                "role": "测试",
                "scores": {"C": 1, "D": 2, "I": 1, "R": 2, "P": 2, "T": 1},
            },
        }
        bindings = {
            "开发": [
                {"stage": "deep_build", "when": {"C": {"gte": 3}}},
                {"stage": "std_build"},
            ],
            "测试": [
                {"stage": "unit_check", "when": {"R": {"lte": 2}}},
            ],
        }
        routes = _fictional_routes()
        works_before = copy.deepcopy(works)
        bindings_before = copy.deepcopy(bindings)
        routes_before = copy.deepcopy(routes)

        result = bind(works, bindings, routes, allowed=None)

        self.assertEqual(result["blocked"], {})
        self.assertEqual(
            result["resolved"],
            {
                "后端核心": {
                    "stage": "deep_build",
                    "engine": "alpha-engine",
                    "model": "alpha-pro",
                    "lead": False,
                },
                "简单脚本": {
                    "stage": "std_build",
                    "engine": "alpha-engine",
                    "model": "alpha-std",
                    "lead": False,
                },
                "回归验证": {
                    "stage": "unit_check",
                    "engine": "beta-engine",
                    "model": "beta-fast",
                    "lead": False,
                },
            },
        )
        self.assertEqual(works, works_before)
        self.assertEqual(bindings, bindings_before)
        self.assertEqual(routes, routes_before)

    def test_empty_works_returns_empty_result(self):
        result = bind({}, {"开发": [{"stage": "std_build"}]}, _fictional_routes())
        self.assertEqual(result, {"resolved": {}, "blocked": {}})

    def test_authorization_fallback_and_block(self):
        works = {
            "功能实现": {"role": "开发", "scores": dict(C=4,D=3,I=3,R=2,P=2,T=1)},
            "专项测试": {"role": "测试", "scores": dict(C=1,D=3,I=3,R=2,P=2,T=1)},
        }
        bindings = {
            "开发": [
                {"stage": "unit_check", "when": {"C": {"gte": 3}}},
                {"stage": "std_build"},
            ],
            "测试": [{"stage": "unit_check"}],
        }
        result = bind(works, bindings, _fictional_routes(), allowed=["alpha-engine"])

        self.assertEqual(
            result["resolved"]["功能实现"],
            {
                "stage": "std_build",
                "engine": "alpha-engine",
                "model": "alpha-std",
                "lead": False,
            },
        )
        self.assertIn("专项测试", result["blocked"])
        self.assertIn("未获授权", result["blocked"]["专项测试"])

    def test_empty_allowed_blocks_all_works(self):
        works = {"任务A": {"role": "开发", "scores": dict(C=1,D=3,I=3,R=2,P=2,T=1)}}
        bindings = {"开发": [{"stage": "std_build"}]}
        result = bind(works, bindings, _fictional_routes(), allowed=[])
        self.assertEqual(result["resolved"], {})
        self.assertIn("任务A", result["blocked"])
        self.assertIn("未获授权", result["blocked"]["任务A"])

    def test_missing_binding_stage_or_model_gives_blocked(self):
        works = {
            "缺角色绑定": {"role": "未知角色", "scores": {}},
            "空候选绑定": {"role": "空角色", "scores": {}},
            "条件不满足": {"role": "高阶开发", "scores": dict(C=1,D=3,I=3,R=2,P=2,T=1)},
            "缺阶段": {"role": "缺阶段角色", "scores": {}},
            "缺模型": {"role": "缺模型角色", "scores": {}},
            "缺模型回退": {"role": "回退角色", "scores": {}},
        }
        bindings = {
            "空角色": [],
            "高阶开发": [{"stage": "deep_build", "when": {"C": {"gte": 4}}}],
            "缺阶段角色": [{"stage": "nonexistent_stage"}],
            "缺模型角色": [
                {"stage": "empty_model"},
                {"stage": "blank_target"},
                {"stage": "none_target"},
            ],
            "回退角色": [
                {"stage": "nonexistent_stage"},
                {"stage": "empty_model"},
                {"stage": "std_build"},
            ],
        }
        result = bind(works, bindings, _fictional_routes())

        self.assertEqual(set(result["resolved"]), {"缺模型回退"})
        self.assertEqual(result["resolved"]["缺模型回退"]["stage"], "std_build")
        self.assertEqual(
            set(result["blocked"]),
            {"缺角色绑定", "空候选绑定", "条件不满足", "缺阶段", "缺模型"},
        )
        self.assertIn("缺少绑定", result["blocked"]["缺角色绑定"])
        self.assertIn("缺少绑定", result["blocked"]["空候选绑定"])
        self.assertIn("无满足条件", result["blocked"]["条件不满足"])
        self.assertIn("缺少阶段", result["blocked"]["缺阶段"])
        self.assertIn("缺少模型", result["blocked"]["缺模型"])

    def test_lead_cannot_review_lead_reviewer_falls_back(self):
        works = {
            "审核": {"role": "审查", "scores": {}, "independent_of": ["接管实现"]},
            "接管实现": {"role": "接管", "scores": {}},
        }
        bindings = {
            "接管": [{"stage": "lead_takeover"}],
            "审查": [{"stage": "lead_accept"}, {"stage": "peer_review"}],
        }
        result = bind(works, bindings, _fictional_routes())

        self.assertEqual(result["blocked"], {})
        self.assertEqual(result["resolved"]["接管实现"]["stage"], "lead_takeover")
        self.assertTrue(result["resolved"]["接管实现"]["lead"])
        self.assertEqual(result["resolved"]["审核"]["stage"], "peer_review")
        self.assertFalse(result["resolved"]["审核"]["lead"])

    def test_lead_conflict_producer_falls_back_when_reviewer_is_forced_lead(self):
        works = {
            "核心实现": {"role": "开发", "scores": {}},
            "最终验收": {"role": "验收", "scores": {}, "independent_of": ["核心实现"]},
        }
        bindings = {
            "开发": [{"stage": "lead_takeover"}, {"stage": "deep_build"}],
            "验收": [{"stage": "lead_accept"}],
        }
        result = bind(works, bindings, _fictional_routes())

        self.assertEqual(result["blocked"], {})
        self.assertEqual(result["resolved"]["核心实现"]["stage"], "deep_build")
        self.assertFalse(result["resolved"]["核心实现"]["lead"])
        self.assertEqual(result["resolved"]["最终验收"]["stage"], "lead_accept")
        self.assertTrue(result["resolved"]["最终验收"]["lead"])

    def test_lead_conflict_both_switchable_keeps_producer_primary(self):
        works = {
            "复核": {"role": "复核角色", "scores": {}, "independent_of": ["产出"]},
            "产出": {"role": "产出角色", "scores": {}},
        }
        bindings = {
            "产出角色": [{"stage": "lead_takeover"}, {"stage": "deep_build"}],
            "复核角色": [{"stage": "lead_accept"}, {"stage": "peer_review"}],
        }
        result = bind(works, bindings, _fictional_routes())

        self.assertEqual(result["blocked"], {})
        self.assertTrue(result["resolved"]["产出"]["lead"])
        self.assertFalse(result["resolved"]["复核"]["lead"])

    def test_lead_conflict_without_fallback_blocks_reviewer(self):
        works = {
            "产出": {"role": "接管", "scores": {}},
            "复核": {"role": "验收", "scores": {}, "independent_of": ["产出"]},
        }
        bindings = {
            "接管": [{"stage": "lead_takeover"}],
            "验收": [{"stage": "lead_accept"}],
        }
        result = bind(works, bindings, _fictional_routes())

        self.assertIn("产出", result["resolved"])
        self.assertTrue(result["resolved"]["产出"]["lead"])
        self.assertIn("复核", result["blocked"])
        self.assertIn("独立", result["blocked"]["复核"])

    def test_non_lead_sessions_may_share_engine_and_model(self):
        works = {
            "开发A": {"role": "开发", "scores": {}},
            "审查A": {"role": "审查", "scores": {}, "independent_of": ["开发A"]},
            "主控产出": {"role": "接管", "scores": {}},
            "同引擎子会话": {"role": "子会话", "scores": {}, "independent_of": ["主控产出"]},
        }
        bindings = {
            "开发": [{"stage": "deep_build"}],
            "审查": [{"stage": "peer_review"}],
            "接管": [{"stage": "lead_takeover"}],
            "子会话": [{"stage": "host_sub"}],
        }
        result = bind(works, bindings, _fictional_routes())

        self.assertEqual(result["blocked"], {})
        self.assertEqual(result["resolved"]["开发A"]["model"], result["resolved"]["审查A"]["model"])
        self.assertEqual(result["resolved"]["开发A"]["engine"], result["resolved"]["审查A"]["engine"])
        self.assertTrue(result["resolved"]["主控产出"]["lead"])
        self.assertFalse(result["resolved"]["同引擎子会话"]["lead"])
        self.assertEqual(
            result["resolved"]["主控产出"]["engine"],
            result["resolved"]["同引擎子会话"]["engine"],
        )

    def test_dense_independence_graph_avoids_exponential_backtracking(self):
        size = 30
        names = [f"w{i}" for i in range(size)]
        works = {
            name: {
                "role": "混合",
                "scores": {},
                "independent_of": names[:names.index(name)],
            }
            for name in names
        }
        bindings = {"混合": [{"stage": "lead_takeover"}, {"stage": "std_build"}]}
        result = bind(works, bindings, _fictional_routes())

        self.assertEqual(result["blocked"], {})
        self.assertEqual(len(result["resolved"]), size)
        lead_count = sum(1 for item in result["resolved"].values() if item["lead"])
        self.assertEqual(lead_count, 1)

    def test_delegates_condition_evaluation_to_rules_matches(self):
        works = {"实现": {"role": "开发", "scores": {"C": 3}}}
        bindings = {
            "开发": [
                {"stage": "deep_build", "when": {"C": {"gte": 3}}},
                {"stage": "std_build"},
            ]
        }
        with mock.patch.object(binding_mod, "matches", return_value=False) as mocked:
            result = bind(works, bindings, _fictional_routes())
        mocked.assert_called_once_with({"C": 3}, {"C": {"gte": 3}})
        self.assertEqual(result["resolved"]["实现"]["stage"], "std_build")

    def test_invalid_candidate_even_if_unused(self):
        for candidate in [None, {}, {"stage": "test", "engine": "other"},
                          {"stage": "test", "when": {"C": {"gte": 5}}}]:
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                bind({}, {"开发": [candidate]}, _fictional_routes())
