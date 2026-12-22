"""Configurable deterministic decision rules over six-dimension scores."""

DIMS = frozenset(("C", "D", "I", "R", "P", "T"))
OPS = frozenset(("gte", "lte"))
MODES = frozenset(("joint", "modules"))
STEP_KEYS = frozenset(("id", "role", "select", "when", "any", "expand", "independent_of"))
SCORE_ORDER = ("C", "D", "I", "R", "P", "T")

__all__ = ("decide", "matches", "validate_when")


def _score_int(value, label):
    if type(value) is not int or not 0 <= value <= 4:
        raise ValueError(f"{label} 须为 0..4 整数")


def _nonempty_str(value, label):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError(f"{label} 须为非空可打印字符串")


def _validate_scores(scores):
    if not isinstance(scores, dict) or scores.keys() != DIMS:
        raise ValueError("scores 须包含完整的六维分数字段 C/D/I/R/P/T")
    for dim, value in scores.items():
        _score_int(value, f"scores[{dim}]")


def validate_when(when, path="when"):
    if not isinstance(when, dict) or not when:
        raise ValueError(f"{path} 须为非空条件对象")
    for dim, spec in when.items():
        if not isinstance(dim, str) or dim not in DIMS:
            raise ValueError(f"{path} 包含未知维度: {dim!r}")
        if not isinstance(spec, dict) or not spec:
            raise ValueError(f"{path}.{dim} 须为非空比较对象")
        for op, threshold in spec.items():
            if not isinstance(op, str) or op not in OPS:
                raise ValueError(f"{path}.{dim} 包含不允许的比较符: {op!r}")
            _score_int(threshold, f"{path}.{dim}.{op}")


def _validate_any(clauses, path="any"):
    if not isinstance(clauses, list) or not clauses:
        raise ValueError(f"{path} 须为非空条件列表")
    for idx, clause in enumerate(clauses):
        validate_when(clause, f"{path}[{idx}]")


def _validate_mode(value, label):
    if not isinstance(value, str) or value not in MODES:
        raise ValueError(f"{label} 仅允许 joint 或 modules")


def _validate_branches(branches, value_key, value_check, path):
    if not isinstance(branches, list) or not branches:
        raise ValueError(f"{path} 须为非空分支列表")
    last = len(branches) - 1
    for idx, branch in enumerate(branches):
        bpath = f"{path}[{idx}]"
        if not isinstance(branch, dict):
            raise ValueError(f"{bpath} 须为对象")
        if idx == last:
            if branch.keys() != {"otherwise"}:
                raise ValueError(f"{bpath} 末项须仅包含 otherwise")
            value_check(branch["otherwise"], f"{bpath}.otherwise")
            continue
        if "otherwise" in branch:
            raise ValueError(f"{bpath} 仅末项允许使用 otherwise")
        has_when = "when" in branch
        has_any = "any" in branch
        if has_when == has_any:
            raise ValueError(f"{bpath} 须且仅须包含 when 或 any 之一")
        cond_key = "when" if has_when else "any"
        if branch.keys() != {cond_key, value_key}:
            raise ValueError(f"{bpath} 字段非法，仅允许 {cond_key} 与 {value_key}")
        if has_when:
            validate_when(branch["when"], f"{bpath}.when")
        else:
            _validate_any(branch["any"], f"{bpath}.any")
        value_check(branch[value_key], f"{bpath}.{value_key}")


def _validate_policy(policy):
    if not isinstance(policy, dict) or policy.keys() != {"modes", "steps"}:
        raise ValueError("policy 须仅包含 modes 与 steps")
    _validate_branches(policy["modes"], "value", _validate_mode, "modes")
    steps = policy["steps"]
    if not isinstance(steps, list):
        raise ValueError("steps 须为列表")
    seen_ids = set()
    for idx, step in enumerate(steps):
        spath = f"steps[{idx}]"
        if not isinstance(step, dict) or not step.keys() <= STEP_KEYS:
            raise ValueError(f"{spath} 包含不允许的字段")
        if "id" not in step:
            raise ValueError(f"{spath} 缺少 id")
        step_id = step["id"]
        _nonempty_str(step_id, f"{spath}.id")
        if step_id in seen_ids:
            raise ValueError(f"{spath}.id 重复: {step_id!r}")
        has_role = "role" in step
        has_select = "select" in step
        if has_role == has_select:
            raise ValueError(f"{spath} 须且仅须包含 role 或 select 之一")
        if has_role:
            _nonempty_str(step["role"], f"{spath}.role")
        else:
            _validate_branches(step["select"], "role", _nonempty_str, f"{spath}.select")
        if "when" in step and "any" in step:
            raise ValueError(f"{spath} 不能同时包含 when 与 any")
        if "when" in step:
            validate_when(step["when"], f"{spath}.when")
        elif "any" in step:
            _validate_any(step["any"], f"{spath}.any")
        if "expand" in step and type(step["expand"]) is not bool:
            raise ValueError(f"{spath}.expand 须为布尔值")
        if "independent_of" in step:
            deps = step["independent_of"]
            if not isinstance(deps, list):
                raise ValueError(f"{spath}.independent_of 须为前置 ID 列表")
            seen_deps = set()
            for dep in deps:
                if not isinstance(dep, str) or dep not in seen_ids:
                    raise ValueError(f"{spath}.independent_of 引用无效或非前置步骤: {dep!r}")
                if dep in seen_deps:
                    raise ValueError(f"{spath}.independent_of 包含重复引用: {dep!r}")
                seen_deps.add(dep)
        seen_ids.add(step_id)


def _eval_when(scores, when):
    checks = []
    matched = True
    for dim, spec in when.items():
        actual = scores[dim]
        for op, threshold in spec.items():
            ok = actual >= threshold if op == "gte" else actual <= threshold
            checks.append({
                "dim": dim,
                "op": op,
                "threshold": threshold,
                "actual": actual,
                "ok": ok,
            })
            if not ok:
                matched = False
    return matched, checks


def _eval_any(scores, clauses):
    clause_traces = []
    matched = False
    matched_index = None
    for idx, clause in enumerate(clauses):
        ok, checks = _eval_when(scores, clause)
        clause_traces.append({"index": idx, "matched": ok, "checks": checks})
        if ok and not matched:
            matched = True
            matched_index = idx
    return matched, {"matched_index": matched_index, "clauses": clause_traces}


def _eval_condition(scores, item):
    if "when" in item:
        ok, checks = _eval_when(scores, item["when"])
        return ok, {"kind": "when", "matched": ok, "checks": checks}
    if "any" in item:
        ok, detail = _eval_any(scores, item["any"])
        return ok, {"kind": "any", "matched": ok, **detail}
    return True, {"kind": "always", "matched": True}


def _eval_branches(scores, branches, value_key):
    last = len(branches) - 1
    for idx, branch in enumerate(branches):
        if idx == last:
            value = branch["otherwise"]
            return value, {"value": value, "branch": idx, "kind": "otherwise"}
        ok, cond_trace = _eval_condition(scores, branch)
        if ok:
            value = branch[value_key]
            return value, {"value": value, "branch": idx, **cond_trace}
    raise ValueError("分支未命中任何项")


def matches(scores, when):
    _validate_scores(scores)
    validate_when(when)
    return all(scores[dim] >= limit if op == "gte" else scores[dim] <= limit
               for dim, spec in when.items() for op, limit in spec.items())


def decide(scores, policy):
    """Validate scores and rules policy, then return deterministic decision and trace."""
    _validate_scores(scores)
    _validate_policy(policy)

    mode, mode_trace = _eval_branches(scores, policy["modes"], "value")
    out_steps = []
    step_traces = []
    generated_ids = set()

    for step in policy["steps"]:
        step_id = step["id"]
        included, cond_trace = _eval_condition(scores, step)
        if not included:
            step_traces.append({
                "id": step_id,
                "included": False,
                "condition": cond_trace,
            })
            continue

        if "role" in step:
            role = step["role"]
            role_trace = {"kind": "fixed", "role": role}
        else:
            role, branch_trace = _eval_branches(scores, step["select"], "role")
            role_trace = {
                "kind": "select",
                "role": role,
                "branch": branch_trace["branch"],
                "match": {
                    key: val
                    for key, val in branch_trace.items()
                    if key not in ("value", "branch")
                },
            }

        expand = step.get("expand", False)
        raw_deps = step.get("independent_of", [])
        kept_deps = [dep for dep in raw_deps if dep in generated_ids]
        dropped_deps = [dep for dep in raw_deps if dep not in generated_ids]

        out_steps.append({
            "id": step_id,
            "role": role,
            "expand": expand,
            "independent_of": kept_deps,
        })
        generated_ids.add(step_id)
        step_traces.append({
            "id": step_id,
            "included": True,
            "condition": cond_trace,
            "role": role_trace,
            "expand": expand,
            "independent_of": list(kept_deps),
            "dropped_independent_of": dropped_deps,
        })

    return {
        "mode": mode,
        "steps": out_steps,
        "trace": {
            "scores": {dim: scores[dim] for dim in SCORE_ORDER},
            "mode": mode_trace,
            "steps": step_traces,
        },
    }
