"""Bind local drafts and optional, anonymous model explanations to the same evidence."""
import json
import os
import subprocess
import sys
import tempfile

import routing
from diagnosis import parse_suggestion
from strategy import digest
from delegation.policy import STAGE_MODELS, PATCH_MODELS, READ_ONLY_STAGES, EDIT_REQUIRED_STAGES, default_profile

SCHEMA = """
CREATE TABLE IF NOT EXISTS optimization_reports (
  id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
  snapshot TEXT NOT NULL, tasks TEXT NOT NULL, result TEXT NOT NULL
);
"""


def _drafts(report, models, timeouts):
    # A recommendation about category X cannot authorize an arbitrary change
    # to another stage. Compare the current assignment with direct evidence.
    for row in report["suggestions"]:
        stage = row["stage"]
        best, other = row["candidate"], row["comparison"]
        if (other["route"] == models.get("routes", {}).get(stage)
                and best["route"] in models["options"][stage]):
            yield dict(stage=stage, category=row["category"], role=best["role"],
                       capability=best["capability"], old=other["route"], value=best["route"],
                       reason=f'同类独立任务 {best["samples"]} / {other["samples"]} 项，均分 {best["score"]} / {other["score"]}')
    observed = {}
    for row in report["timeoutGroups"]:
        if row["stage"]:
            observed.setdefault(row["profile"], set()).add(row["stage"])
    for row in report["timeoutGroups"]:
        step, name = row["suggestion"], row["profile"]
        if not step or row["version"] != timeouts.get("version"):
            continue
        profile = timeouts["profiles"].get(name)
        if not profile or any(profile[k]*60 != row[k+"Seconds"] for k in ("idle", "limit", "grace")):
            continue
        # Shared profiles also apply to stages without observations.
        affected = set(observed[name])
        for stage in STAGE_MODELS:
            if ((stage not in EDIT_REQUIRED_STAGES and default_profile(stage, False) == name)
                    or (stage not in READ_ONLY_STAGES and default_profile(stage, True) == name)):
                affected.add(stage)
        if name == "implement":
            affected.update(PATCH_MODELS)
        yield dict(profile=name, field=step["field"], old=step["from"]//60,
                   value=step["to"]//60, stages=sorted(affected),
                   reason=f'{row["agent"]} / {row["stage"]} · {row["timeouts"]} / {row["samples"]} 项超时')


def advice(db, state, analysis):
    models = state.get("models", {})
    timeouts = state.get("timeouts", {})
    key, drafts = None, []
    if not analysis["stale"]:
        report = analysis["report"]
        key = digest([state["evidence"], analysis["revision"], report["algorithmVersion"],
                      models.get("version"), models.get("routes"),
                      timeouts.get("version"), timeouts.get("profiles")])
        drafts = list(_drafts(report, models, timeouts))
    history = []
    for at, snapshot, raw in db.execute(
            "SELECT created,snapshot,result FROM optimization_reports ORDER BY id DESC"):
        item = json.loads(raw)
        history.append(dict(at=at, stale=snapshot != key or bool(history),
                            source=item["source"], reason=item["reason"], changes=item["changes"]))
    for at, evidence, raw in db.execute("SELECT created,evidence,findings FROM diagnoses ORDER BY created DESC"):
        if evidence != state["evidence"]:
            history.append(dict(at=at, stale=True, source="主控", items=json.loads(raw)))
    return dict(key=key, drafts=drafts, history=sorted(history, key=lambda x:x["at"], reverse=True))


def apply_draft(db, state, analysis, path, data):
    """Only commit a freshly validated, explicitly confirmed complete draft."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        revision, = db.execute("SELECT revision FROM analysis_state").fetchone()
        current = advice(db, state, analysis)
        if (not isinstance(data, dict) or revision != analysis["revision"] or not current["key"] or data.get("key") != current["key"]
                or data.get("change") not in current["drafts"]):
            raise RuntimeError("策略或证据已变化，请重新确认")
        item = current["drafts"][current["drafts"].index(data["change"])]
        if "stage" in item:
            model = state["models"]
            routing.save(path.with_suffix(".routes.db"), model, {**model["routes"], item["stage"]:item["value"]})
        else:
            from policy_store import update_policy
            timeouts, name = state["timeouts"], item["profile"]
            profiles = timeouts["profiles"].copy()
            profiles[name] = {**profiles[name], item["field"]:item["value"]}
            update_policy(path, timeouts["version"], profiles=profiles)
    return {"saved": True}


def packet(analysis, drafts, reviewer):
    """Do not send names, paths, categories, text, or the reviewer's own grades."""
    report = analysis["report"]
    pairs = []
    for row in report["suggestions"]:
        pair = (row["candidate"], row["comparison"])
        if any(entry["route"] == "claude/" + reviewer for entry in pair):
            continue
        pairs.append(dict(stage=row["stage"], candidates=[
            dict(model=v["route"], tasks=v["samples"], score=v["score"]) for v in pair]))
    allowed = [{"stage": d["stage"], "model": d["value"]} for d in drafts if "stage" in d
               and any(p["stage"] == d["stage"] and p["candidates"][0]["model"] == d["value"]
                       and p["candidates"][1]["model"] == d["old"] for p in pairs)]
    return dict(pairs=pairs, allowed=allowed)


def explain(model, summary):
    """Explicit CLI job, isolated from the board's scored tasks. Never run on page load."""
    if not summary["pairs"]:
        raise ValueError("没有可独立复核的同类模型对照")
    prompt = ('仅解释所附匿名对照，不得将分差解释为因果。仅输出 JSON 对象，reason 为中文，'
              'routes 为阶段到模型的映射，只能从 allowed 中选择，也可为空。\n' + json.dumps(summary))
    with tempfile.TemporaryDirectory() as cwd:
        command = [sys.executable, str(routing.delegate_script("claude")), "--cwd", cwd,
                   "--stage", "review", "--engine", "claude", "--model", model, "--timeout", "150"]
        env = {k:v for k,v in os.environ.items() if k not in ("MELON_BOARD_DB", "MELON_BOARD_RUN")}
        result = subprocess.run(command, input=prompt, text=True, stdout=subprocess.PIPE, env=env)
    events = [json.loads(line) for line in result.stdout.splitlines()]
    if result.returncode or not events or events[-1]["event"] != "result" or events[-1]["status"] != "SUCCESS":
        code = events[-1].get("failure_code") if events else None
        raise ValueError("诊断未完成 · " + (code or "protocol"))
    return parse_suggestion(events[-1]["response"])


def diagnose(db, model, snapshot):
    frame = snapshot()
    opt = frame["strategy"]["optimization"]
    if not opt["key"]:
        raise ValueError("分析已过期，请先 analyze --refresh")
    data = packet(frame["analysis"], opt["drafts"], model)
    result = explain(model, data)
    changes = []
    for stage, route in result["routes"].items():
        if {"stage":stage, "model":route} not in data["allowed"]:
            raise ValueError("诊断建议超出当前阶段的候选范围")
        changes.append(next(d for d in opt["drafts"] if d.get("stage")==stage and d["value"]==route))
    latest = snapshot()
    current = latest["strategy"]["optimization"]
    if current["key"] != opt["key"] or any(d not in current["drafts"] for d in changes):
        raise ValueError("诊断期间策略或证据已变化")
    report = dict(source="Claude Code / "+model, reason=result["reason"], changes=changes)
    tasks = [r["task"] for r in frame["runs"] if r.get("assessment")]
    with db:
        db.execute("INSERT INTO optimization_reports(snapshot,tasks,result) VALUES(?,?,?)",
                   (opt["key"], json.dumps(tasks), json.dumps(report, ensure_ascii=False)))
    return report
