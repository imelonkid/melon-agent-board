"""Scored plans. Only the last pass sees the installed stage routes."""
import hashlib
import json
from pathlib import Path

from . import _alias, _fields, _items, _text
from .binding import bind
from .rules import decide

DEFAULT_POLICY = Path(__file__).with_name("defaults.json")


def load_policy(path):
    policy = json.loads(Path(path).read_text(encoding="utf-8"))
    _fields(policy, ("version", "rules", "bindings"))
    if type(policy["version"]) is not int or policy["version"] < 1:
        raise ValueError("策略版本须为正整数")
    return policy


def _evaluate(data, rules):
    result = decide(data["scores"], rules)
    _items(data["evidence"])
    if data["scores"].keys() != data["evidence"].keys():
        raise ValueError("每个评分维度须提供依据")
    return result


def expand(data, rules):
    _fields(data, ("base", "goal", "scores", "evidence", "criteria"), ("modules", "constraints"))
    _text(data["goal"])
    if type(data["base"]) is not int or data["base"] < 0:
        raise ValueError("base 须为非负整数")
    if "constraints" in data:
        _text(data["constraints"])
    _items(data["criteria"])
    if not data["criteria"]:
        raise ValueError("请填写验收项")
    decision = _evaluate(data, rules)
    modules = data.get("modules", {})
    if not isinstance(modules, dict):
        raise ValueError("模块须为对象")
    assigned = set()
    local = {}
    for name, module in modules.items():
        _alias(name)
        _fields(module, ("criteria",), ("scores", "evidence"))
        keys = module["criteria"]
        if not isinstance(keys, list) or not keys:
            raise ValueError("模块须关联验收项")
        for key in keys:
            if not isinstance(key, str) or key not in data["criteria"] or key in assigned:
                raise ValueError("模块验收项未知或重复归属")
            assigned.add(key)
        if "scores" in module or "evidence" in module:
            _fields(module, ("criteria", "scores", "evidence"))
            local[name] = _evaluate(module, rules)
    if modules and assigned != data["criteria"].keys():
        raise ValueError("存在未分配模块的验收项")

    split = decision["mode"] == "modules"
    if split and len(modules) < 2:
        raise ValueError("模块分支至少需要两个实际模块，请补充模块或重新评估可拆分度")
    # Joint implementation must meet the strongest module requirements.
    # The task's D/I always describe the task boundary, not an individual unit.
    if local and not split:
        scores = dict(data["scores"])
        for dim in "CRPT":
            scores[dim] = max(scores[dim], *(modules[m]["scores"][dim] for m in local))
        decision = decide(scores, rules)
    else:
        scores = data["scores"]

    global_steps = {step["id"]: step for step in decision["steps"]}
    extra = {name: {s["id"]: s for s in result["steps"]} for name, result in local.items()}
    works, groups = {}, {}
    previous = []
    for spec in rules["steps"]:
        key = spec["id"]
        common = global_steps.get(key)
        # A module can add a gate but never remove a shared gate.
        if common and not (split and common["expand"]):
            targets = {None: common}
        else:
            targets = {name: extra.get(name, {}).get(key, common) for name in modules}
        group = []
        for name, step in targets.items():
            if not step:
                continue
            work = f"{key}-{name}" if name else key
            _alias(work)
            if work in works:
                raise ValueError("展开后的工作名重复")
            module = modules[name] if name else {}
            works[work] = dict(role=step["role"], scores=module.get("scores", scores),
                               criteria=module.get("criteria", list(data["criteria"])),
                               deps=previous, independent_of=[
                                   w for dep in spec.get("independent_of", []) for w in groups.get(dep, [])])
            group.append(work)
        if group:
            previous = groups[key] = group
    if not works or (split and not any(s["expand"] for s in decision["steps"])):
        raise ValueError("工作流缺少可执行步骤或模块分支")
    return dict(decision=decision, modules=local, works=works)


def prepare(data, policy, routes, allowed):
    logic = expand(data, policy["rules"])
    result = bind(logic["works"], policy["bindings"], routes, allowed=allowed)
    digest = hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()
    return dict(profile=data, policyVersion=policy["version"], policyDigest=digest,
                routeVersion=routes["version"], allowed=allowed, **logic, **result)


def to_plan(snapshot):
    if snapshot["blocked"]:
        raise ValueError("绑定受阻，未登记计划：" + json.dumps(snapshot["blocked"], ensure_ascii=False))
    data = snapshot["profile"]
    works = {}
    for name, work in snapshot["works"].items():
        target = snapshot["resolved"][name]
        works[name] = dict(owner=target["engine"], model=target["model"], role=work["role"],
                           criteria=work["criteria"], deps={w: "完成交接" for w in work["deps"]})
    lead = {item["lead"] for item in snapshot["resolved"].values()}
    choice = "hybrid" if len(lead) > 1 else "direct" if True in lead else "delegate"
    plan = dict(base=data["base"], goal=data["goal"], criteria=data["criteria"], works=works,
                choice=choice, reason="评分策略 " + snapshot["decision"]["mode"],
                policy=snapshot["policyDigest"])
    if "constraints" in data:
        plan["constraints"] = data["constraints"]
    return plan
