"""Resolve an expanded plan against a stage-route snapshot. No model calls."""
from graphlib import TopologicalSorter

from . import _fields, _text
from .rules import matches, validate_when


def _validate_bindings(bindings):
    if not isinstance(bindings, dict):
        raise ValueError("bindings 须为角色映射")
    for role, candidates in bindings.items():
        _text(role)
        if not isinstance(candidates, list):
            raise ValueError(f"{role} 的候选须为列表")
        for candidate in candidates:
            _fields(candidate, ("stage",), ("when", "source"))
            if "source" in candidate and candidate["source"] != "native":
                raise ValueError("可选 source 仅允许 native")
            _text(candidate["stage"])
            if "when" in candidate:
                validate_when(candidate["when"])


def _candidates(work, bindings, routes, allowed):
    role = work["role"]
    if not bindings.get(role):
        return [], f"角色 {role} 缺少绑定配置"
    choices, reasons = [], []
    for rule in bindings[role]:
        if "when" in rule and not matches(work["scores"], rule["when"]):
            continue
        stage = rule["stage"]
        if stage not in routes["routes"]:
            reasons.append(f"路由中缺少阶段 {stage}")
            continue
        engine, _, model = (routes["routes"][stage] or "").partition("/")
        if not engine or not model:
            reasons.append(f"阶段 {stage} 缺少模型配置")
            continue
        lead = stage in routes["lead"]
        if allowed is not None and not lead and engine not in allowed:
            reasons.append(f"阶段 {stage} 的执行端 {engine} 未获授权")
            continue
        target = dict(stage=stage, engine=engine, model=model, lead=lead)
        if "source" in rule:
            if not lead or (allowed is not None and "native" not in allowed):
                reasons.append(f"阶段 {stage} 需要宿主路由且须授权原生代理")
                continue
            target["source"] = rule["source"]
        audit = routes.get("requiredReviews", {}).get(stage)
        if audit:
            reviewer = routes["routes"].get(audit)
            if not reviewer or (allowed is not None and reviewer.partition("/")[0] not in allowed):
                reasons.append(f"阶段 {stage} 必须的 {audit} 复核路由未配置或未获授权")
                continue
            target["reviewRoute"] = reviewer
        choices.append(target)
    return choices, "；".join(reasons) or f"角色 {role} 无满足条件的绑定候选"


def bind(works, bindings, routes, *, allowed=None):
    """Inputs except bindings come from the expander, stage router and CLI."""
    _validate_bindings(bindings)
    choices, blocked, resolved = {}, {}, {}
    refs = {k: v.get("independent_of", []) for k, v in works.items()}
    peers = {k: set(v) for k, v in refs.items()}
    for name, work in works.items():
        for other in refs[name]:
            peers[other].add(name)
        candidates, why = _candidates(work, bindings, routes, allowed)
        if candidates:
            choices[name] = candidates
        else:
            blocked[name] = why

    # Reserve the single host identity for nodes with no external alternative.
    # Otherwise prefer authors before reviewers and preserve candidate priority.
    order = TopologicalSorter(refs).static_order()
    leads = set()
    for name in sorted((k for k in order if k in choices),
                       key=lambda k: any(not c["lead"] for c in choices[k])):
        for candidate in choices[name]:
            if candidate["lead"]:
                if not leads.isdisjoint(peers[name]):
                    continue
                leads.add(name)
            resolved[name] = candidate
            break
        else:
            blocked[name] = "宿主与独立审查职责冲突，缺少其他获准候选"
    return {"resolved": resolved, "blocked": blocked}
