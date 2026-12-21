"""主控结项评估。只接受指定任务的完整轮次集。"""
from collections import defaultdict
from datetime import datetime
from statistics import mean

WEIGHTS = {"quality": 50, "speed": 20, "rework": 15, "economy": 15}
MIN_TASKS = 3


def assess(runs, report):
    if not runs or not isinstance(report, dict):
        raise ValueError("请提供已有任务的评估对象")
    ids = {r["run"] for r in runs}
    scores = report.get("scores")
    if not isinstance(scores, dict) or set(scores) != ids:
        raise ValueError("每个 run 都需独立评分")
    if any(r["events"][-1]["kind"] not in ("accepted", "rejected", "failed") for r in runs):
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
    score = round(sum(WEIGHTS[k] * v for k, v in parts.items()) / weight, 1)
    times = [datetime.fromisoformat(e["at"].replace("Z", "+00:00")) for r in runs for e in r["events"]]
    return dict(category=report["category"], strategy=report["strategy"], reason=report["reason"],
                lead_tokens=lead, baseline_tokens=base, saved=saved, scores=scores, score=score,
                parts=parts, coverage=weight, rework_runs=repeat, version=1,
                seconds=round((max(times) - min(times)).total_seconds(), 2))


def rankings(runs):
    """同一任务内同模型先取均值，避免多次重试放大样本权重。"""
    reports = {r["task"]: r["assessment"] for r in runs if r.get("assessment")}
    buckets = defaultdict(lambda: defaultdict(list))
    for r in runs:
        report = reports.get(r["task"])
        model = next((e["selected_model"] for e in r["events"] if e.get("selected_model")), None)
        if report and model:
            stage = r.get("route", {}).get("stage")
            key = (report["category"], stage, r.get("engine","Antigravity"), model)
            buckets[key][r["task"]].append(report["scores"][r["run"]])
    result = []
    for (category, stage, agent, model), tasks in buckets.items():
        score = round(mean(mean(values) for values in tasks.values()), 1)
        result.append(dict(category=category, stage=stage, agent=agent, model=model, score=score,
                           samples=len(tasks), eligible=len(tasks) >= MIN_TASKS))
    return sorted(result, key=lambda x: (x["category"], x["stage"] or "", not x["eligible"], -x["score"], x["model"]))
