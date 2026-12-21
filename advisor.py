"""Local evidence, manual AI reviews and version-bound changes."""
import json
import re
from collections import defaultdict
import routing
from impact import compare
from optimization import recommend
from scoring import rankings
from strategy import digest

SCHEMA = """
CREATE TABLE IF NOT EXISTS optimization_reports (
  id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
  snapshot TEXT NOT NULL, tasks TEXT NOT NULL, result TEXT NOT NULL
);
"""
PROFILES = dict(review="只读复核", implement="普通编辑", complex="复杂任务", assets="素材生成")


def observations(runs):
    rows = []
    for r in runs:
        last = r["events"][-1]
        if last["kind"] not in ("accepted", "failed", "rejected"):
            continue
        t = next((e["timeout"] for e in reversed(r["events"]) if e.get("timeout")), {})
        reason = t.get("reason", "")
        if reason == "stopped" or t.get("profile") not in PROFILES or "version" not in t:
            continue
        rows.append(dict(task=r["task"], profile=t["profile"], version=t["version"],
                         reason=reason, timeout=reason in ("idle", "limit")))
    return rows


def change(label, old, value, **target):
    return dict(label=label, old=old, value=value, **target)


def peers(runs):
    groups = defaultdict(set)
    for row in rankings(runs):
        if row["eligible"]:
            engine = "claude" if row["agent"]=="Claude Code" else "agy"
            name = re.sub("[ ()]+","-",row["model"].lower()).strip("-")
            groups[row["category"]].add(engine+"/"+name)
    return [group for group in groups.values() if len(group)>1]


def analyze(db, runs, state):
    policy = state["timeouts"]
    profiles, version = policy["profiles"], policy["version"]
    models = state.get("models", {})
    key = digest([state["evidence"], version, profiles, models.get("version"), models.get("routes")])
    scored = {r["task"]:r["assessment"] for r in runs if r.get("assessment")}
    rows = observations(runs)
    items = []
    def add(title, reason, action, tasks, *, kind, metric, tone="warn", **extra):
        items.append(dict(title=title, reason=reason, action=action, kind=kind, metric=metric, tone=tone,
                          tasks=list(dict.fromkeys(tasks))[-5:][::-1], **extra))

    for item in recommend(rows, profiles, version):
        p, f = item["profile"], item["field"]
        label = PROFILES[p] + (" · 无进展时限" if f=="idle" else " · 总上限")
        add(label, f"当前版本 {item['total']} 个独立任务中有 {item['count']} 个发生超时。",
            "适当延长时限，下一版继续观察超时率。", item["tasks"],
            kind="incident", tone="bad", metric=f"{item['count']} / {item['total']} 个任务超时",
            change=change(label, profiles[p][f], item["value"], profile=p, field=f))
    eligible = peers(runs)
    if scored and not eligible:
        add("模型对比样本不足", "还没有同一任务类型下的两个模型各自完成至少 3 个已评分任务。",
            "保留当前分工，优先在同类低风险任务中验证候选模型。", [],
            kind="data", tone="faint", metric="暂无可对比组")
    failed = [r for r in runs if r["events"][-1]["kind"]=="failed"]
    legacy = [r["task"] for r in failed if "超时" in r["events"][-1].get("reason","")
              and not r["events"][-1].get("timeout",{}).get("reason")]
    if legacy:
        add("复核历史超时", f"{len(legacy)} 轮缺少可归因的超时记录，不计入调参样本。",
            "检查任务范围和最后一次工具进展，暂不延长当前时限。", legacy,
            kind="incident", tone="faint", metric=f"{len(legacy)} 轮历史超时")
    reads = [r for r in failed if "读取" in r["events"][-1].get("reason","")]
    scope = [r["task"] for r in reads]
    latest = {(r["task"],r["work"]):r for r in runs}
    unresolved = any(latest[r["task"],r["work"]] is r and not r.get("takeover") for r in reads)
    if scope:
        add("核对提示词中的文件范围", f"{len(scope)} 个失败轮次提到读取问题，具体原因需核实。",
            "对照委派提示词与工作目录，检查输入文件是否存在、是否在授权范围内。", scope,
            kind="incident", tone="bad" if unresolved else "warn", metric=f"{len(scope)} 轮涉及读取")
    rework = [t for t,a in scored.items() if a.get("rework_runs")]
    if rework:
        add("减少重复返工", f"{len(scored)} 个已评分任务中有 {len(rework)} 个发生返工。",
            "复盘首轮拒绝原因，将可重复验证的验收条件加入下次委派。", rework,
            kind="process", metric=f"{len(rework)} / {len(scored)} 个任务返工")
    audits = [r for r in runs if r.get("audit",{}).get("reviewer")]
    if audits:
        blocked = [r["task"] for r in audits if r["audit"]["verdict"]=="blocked"]
        add("独立审核与测试", f"{len(audits)} 轮编码关联审核，其中 {len(blocked)} 轮未通过交付检查。",
            "对照编码和审核节点区分代码缺陷与测试失败，保留独立复核。", blocked or [r["task"] for r in audits],
            kind="process", tone="warn" if blocked else "faint", metric=f"{len(blocked)} / {len(audits)} 轮未通过")
    missing = [t for t,a in scored.items() if a.get("lead_tokens") is None or not a.get("baseline_tokens")]
    if missing:
        add("补齐 GPT 节约率依据", f"{len(missing)} / {len(scored)} 个任务缺少主控用量或有效基线。",
            "结项时记录 GPT 实际用量和同口径独立执行基线，暂不推断这些任务的节约率。", missing,
            kind="data", tone="faint", metric=f"{len(missing)} / {len(scored)} 个任务缺数据")
    effects = [dict(name=PROFILES[p], **compare(rows,p,version)) for p in PROFILES]
    stats = dict(comparableGroups=len(eligible), scored=len(scored), reworked=len(rework), missing=len(missing), readFailures=len(scope),
                 unclassified=len(legacy), audits=len(audits), blocked=sum(r["audit"]["verdict"]=="blocked" for r in audits),
                 version=version, effects=effects)
    reports = []
    previous = []
    for at, snapshot, tasks, result in db.execute(
            "SELECT created,snapshot,tasks,result FROM optimization_reports ORDER BY id DESC"):
        if not reports:
            previous = json.loads(tasks)
        reports.append(dict(at=at, stale=snapshot!=key or bool(reports), **json.loads(result)))
    for at, evidence, findings in db.execute("SELECT created,evidence,findings FROM diagnoses ORDER BY created DESC"):
        if evidence!=state["evidence"]:
            reports.append(dict(at=at, stale=True, source="主控", items=json.loads(findings)))
    return dict(key=key, local=items, stats=stats, reports=reports,
                added=len(scored.keys()-set(previous)), available="qwen3.8-flash" in models.get("catalog",{}).get("claude",[]))


def diagnose(db, runs, state):
    opt = state["optimization"]
    models = state.get("models")
    if not models or not opt["available"]:
        raise ValueError("请先检查本机千问文本模型映射")
    tasks = [r["task"] for r in runs if r.get("assessment")]
    if not tasks:
        raise ValueError("需要至少一个已评分任务")
    stats = rankings(runs)
    result = routing.suggest(models, stats, context=opt["stats"])
    changes = []
    eligible = peers(runs)
    skipped = 0
    for k,v in result["routes"].items():
        if models["routes"][k]!=v:
            if not any({models["routes"][k],v} <= group for group in eligible):
                skipped += 1
                continue
            changes.append(change(models["labels"][k], models["routes"][k], v, stage=k))
    if skipped:
        result["reason"] += f"\n有 {skipped} 项模型建议缺少同类对照样本，已禁止直接应用。"
    report = dict(source="千问", reason=result["reason"], changes=changes, count=len(tasks))
    with db:
        db.execute("INSERT INTO optimization_reports(snapshot,tasks,result) VALUES(?,?,?)",
                   (opt["key"],json.dumps(tasks),json.dumps(report,ensure_ascii=False)))


def apply_change(path, state, requested):
    from policy_store import update_policy
    opt = state["optimization"]
    proposals = [item["change"] for item in opt["local"] if "change" in item]
    for report in opt["reports"]:
        if not report["stale"]:
            proposals.extend(report["changes"])
    if requested not in proposals:
        raise RuntimeError("建议已失效，请刷新后重新确认")
    item = proposals[proposals.index(requested)]
    if "stage" in item:
        model = state["models"]
        routing.save(path.with_suffix(".routes.db"), model, {**model["routes"],item["stage"]:item["value"]})
    else:
        t = state["timeouts"]
        profiles = t["profiles"].copy()
        p = item["profile"]
        profiles[p] = {**profiles[p],item["field"]:item["value"]}
        update_policy(path,t["version"],profiles=profiles)
