"""主控结项评估。交付质量与操作可靠性独立计量。"""
from collections import defaultdict
from datetime import datetime
from statistics import mean
import re

from routing import ENGINES

WEIGHTS = {"quality": 50, "speed": 20, "rework": 15, "economy": 15}
MIN_TASKS = 3
SCORE_VERSION = 3


def delivered(run):
    """A terminal verdict alone cannot establish a delivery."""
    events = run["events"]
    return (events[-1]["kind"] in ("accepted", "rejected")
            and ("takeover" not in run or (events[-1]["kind"] == "rejected"
                                            and run.get("audit", {}).get("verified", False)))
            and any(e["kind"] == "submitted" for e in events)
            and not any(e["kind"] in ("unknown", "failed") or e.get("failure")
                        or e.get("timeout", {}).get("reason") for e in events))


def _delivery_scores(runs, scores, repeats):
    previous = set()
    grades, rework = {}, []
    for r in runs:
        if not delivered(r):
            continue
        key = r["run"]
        if key in scores:
            grades[key] = scores[key]
        if r["work"] in previous and key in repeats:
            rework.append(key)
        previous.add(r["work"])
    return grades, rework


def _total(parts, scores):
    if not scores:
        return None
    weight = sum(WEIGHTS[k] for k in parts)
    return round(sum(WEIGHTS[k] * v for k, v in parts.items()) / weight, 1)


def filter_reports(runs):
    """Project existing reports onto current evidence without rewriting stored declarations."""
    groups = defaultdict(list)
    for r in runs:
        groups[r["task"]].append(r)
    for r in runs:
        report = r.get("assessment")
        if not report:
            continue
        scores, repeat = _delivery_scores(groups[r["task"]], report["scores"], report["rework_runs"])
        parts = dict(report["parts"], rework=max(0, 100 - 25 * len(repeat)))
        excluded = {}
        for row in groups[r["task"]]:
            if row["run"] not in scores:
                end = row["events"][-1]
                excluded[row["run"]] = (end.get("failure", {}).get("label") or
                    ("已接管，缺少独立审核依据" if "takeover" in row else
                     "缺少交付评分" if delivered(row) else "无可评分交付"))
        r["assessment"] = dict(report, originalScore=report.get("originalScore", report["score"]),
                               projectionVersion=SCORE_VERSION, excluded=excluded,
                               scores=scores, rework_runs=repeat, parts=parts,
                               score=_total(parts, scores))
    return runs


def assess(runs, report):
    if not runs or not isinstance(report, dict):
        raise ValueError("请提供已有任务的评估对象")
    ids = {r["run"] for r in runs}
    scores = report.get("scores")
    required = {r["run"] for r in runs if delivered(r)}
    if not isinstance(scores, dict) or not required <= scores.keys() <= ids:
        raise ValueError("请为本任务每轮已验收交付独立评分")
    if any(r["events"][-1]["kind"] not in ("accepted", "rejected", "failed", "unknown") for r in runs):
        raise ValueError("请先完成所有轮次的验收或失败确认")
    for field in ("category", "strategy", "reason"):
        text = report.get(field)
        if not isinstance(text, str) or not text.strip() or len(text) > 300:
            raise ValueError("缺少任务类型、策略或评分依据，或文本超过 300 字")
    parts = {key: report.get(key) for key in ("quality", "speed")}
    if any(type(x) is not int or not 0 <= x <= 100 for x in [*scores.values(), *parts.values()]):
        raise ValueError("评分必须为 0–100 整数")
    repeat = report.get("rework_runs")
    if not isinstance(repeat, list) or not all(isinstance(x, str) for x in repeat):
        raise ValueError("请列出实际返工的 run ID，无返工填空列表")
    previous = set()
    eligible = set()
    for run in runs:
        if run["work"] in previous:
            eligible.add(run["run"])
        previous.add(run["work"])
    if not set(repeat) <= eligible or len(set(repeat)) != len(repeat):
        raise ValueError("只有同一分工的后续轮次可标为返工，不能重复")
    # Older clients sent values for every run, including attempts without delivery.
    scores, repeat = _delivery_scores(runs, scores, repeat)
    parts["rework"] = max(0, 100 - 25 * len(repeat))
    lead = report.get("lead_tokens")
    base = report.get("baseline_tokens")
    for number in (lead, base):
        if number is not None and (type(number) is not int or not 0 <= number <= 2**53 - 1):
            raise ValueError("token 数必须是非负整数")
    totals = [e.get("usage", {}).get("total_tokens") for r in runs for e in r["events"]
              if e["kind"] in ("submitted", "failed")]
    saved = None
    if base is not None and (not base or lead is None):
        raise ValueError("节约率需要非零基线和主控用量")
    if base is not None and len(totals) == len(runs) and None not in totals:
        saved = round(100 * (base - lead - sum(totals)) / base, 1)
        parts["economy"] = min(100, max(0, 50 + saved))
    weight = sum(WEIGHTS[k] for k in parts)
    score = _total(parts, scores)
    times = [datetime.fromisoformat(e["at"].replace("Z", "+00:00")) for r in runs for e in r["events"]]
    return dict(category=report["category"], strategy=report["strategy"], reason=report["reason"],
                lead_tokens=lead, baseline_tokens=base, saved=saved, scores=scores, score=score,
                parts=parts, coverage=weight, rework_runs=repeat, version=SCORE_VERSION,
                seconds=round((max(times) - min(times)).total_seconds(), 2))


AGENT_IDS = {label: key for key, label in ENGINES.items()}


def identity(run, agent, model):
    """Never synthesize an ID from a display name or requested route."""
    intent = run.get("resolution", {})
    role = ("author" if "audit" in run else "reviewer" if "reviews" in run
            else intent.get("role") or run.get("role") or "executor")
    # These adapters enforce text-only access, including on older recordings.
    capability = intent.get("capability") or ("text" if agent in ("Codex", "Claude Code") else None)
    observed = intent.get("observed") or model
    route = None
    if agent in AGENT_IDS and observed not in ("auto", "current") and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", observed):
        route = AGENT_IDS[agent] + "/" + observed
    return role, capability, route


def rankings(runs):
    """同一任务内同模型先取均值，避免多次重试放大样本权重。"""
    reports = {r["task"]: r["assessment"] for r in runs if r.get("assessment")}
    buckets = defaultdict(lambda: defaultdict(list))
    for r in runs:
        report = reports.get(r["task"])
        if not report or r["run"] not in report["scores"] or not delivered(r):
            continue
        models = {e["selected_model"] for e in r["events"] if e.get("selected_model")}
        if len(models) != 1:
            continue
        stage = r.get("route", {}).get("stage")
        agent, model = r.get("engine", "Antigravity"), models.pop()
        # Keep old descriptive aggregates intact. No unknown-stage row drives a recommendation.
        context = identity(r, agent, model) if stage else (None, None, None)
        key = (report["category"], stage, agent, model, *context)
        buckets[key][r["task"]].append(report["scores"][r["run"]])
    result = []
    for (category, stage, agent, model, role, capability, route), tasks in buckets.items():
        score = round(mean(mean(values) for values in tasks.values()), 1)
        result.append(dict(category=category, stage=stage, agent=agent, model=model, score=score,
                           role=role, capability=capability, route=route,
                           samples=len(tasks), eligible=len(tasks) >= MIN_TASKS))
    return sorted(result, key=lambda x: (x["category"], x["stage"] or "", not x["eligible"], -x["score"], x["model"]))
