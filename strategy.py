"""Bundled policy metadata and evidence-bound lead reviews."""
import hashlib
import json
from delegation.policy import STAGE_MODELS, PATCH_MODELS, READ_ONLY_STAGES
from policy_store import load_policy
import routing

from scoring import MIN_TASKS

SCHEMA = """
CREATE TABLE IF NOT EXISTS rule_history (
  id INTEGER PRIMARY KEY, observed TEXT DEFAULT CURRENT_TIMESTAMP, version TEXT, changes TEXT
);
CREATE TABLE IF NOT EXISTS diagnoses (
  evidence TEXT PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, findings TEXT
);
"""

def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def policy_snapshot(path=None):
    rules = [
        dict(name="只读阶段", summary="禁止编辑", quote=" · ".join(sorted(READ_ONLY_STAGES))),
        dict(name="受控编码", summary="独立审核与本机测试", quote=" · ".join(sorted(PATCH_MODELS))),
        dict(name="Codex", summary="独立只读子会话", quote="显式指定模型，只发送获准的文本"),
    ]
    models = routing.routes(path.with_suffix(".routes.db") if path else None)
    timeouts = load_policy(path)
    defaults = {**models["routes"], "swarm": "agy/"+STAGE_MODELS["swarm"]}
    idle = {k: p["idle"]*60 for k,p in timeouts["profiles"].items()}
    # Discovery timestamps and unrelated catalog changes must not invalidate evidence.
    version = digest([defaults, models["version"], timeouts["profiles"], timeouts["version"], rules])
    return dict(defaults=defaults, idle=idle, rules=rules, models=models, timeouts=timeouts,
                version=version, threshold=MIN_TASKS, missing=[])


def evidence_key(version, runs):
    # Display-only renames leave the observed delegation evidence unchanged.
    records = [{k: v for k, v in run.items() if k not in ("taskTitle", "workTitle")} for run in runs]
    return digest([version, records])


def strategy(db, runs, snapshot=None):
    result = dict(snapshot or policy_snapshot())
    version = result["version"]
    evidence = evidence_key(version, runs)
    result.update(evidence=evidence, history=[], review=None)
    if db is None:
        return result
    if not result["missing"]:
        with db:
            db.execute("""INSERT INTO rule_history(version, changes)
                SELECT ?,? WHERE NOT EXISTS (
                  SELECT 1 FROM (SELECT version FROM rule_history ORDER BY id DESC LIMIT 1)
                  WHERE version=?)""", (version, json.dumps([r["name"] for r in result["rules"]]), version))
    previous = None
    for at, key, names in db.execute("SELECT observed, version, changes FROM rule_history ORDER BY id"):
        current = set(json.loads(names))
        result["history"].append(dict(at=at, version=key, initial=previous is None,
            added=sorted(current-previous) if previous is not None else [],
            removed=sorted(previous-current) if previous is not None else []))
        previous = current
    result["history"].reverse()
    row = db.execute("SELECT created, findings FROM diagnoses WHERE evidence=?", (evidence,)).fetchone()
    if row:
        result["review"] = dict(at=row[0], items=json.loads(row[1]))
    result["stale"] = not row and bool(db.execute("SELECT 1 FROM diagnoses LIMIT 1").fetchone())
    return result


def save_review(db, runs, report, snapshot=None):
    key = evidence_key((snapshot or policy_snapshot())["version"], runs)
    if not isinstance(report, dict) or report.get("evidence") != key:
        raise ValueError("规则或任务已变化，请重新分析")
    items = report.get("items")
    tasks = {r["task"] for r in runs}
    if not isinstance(items, list) or not items:
        raise ValueError("缺少诊断条目")
    for item in items:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip()
                                                for k in ("title", "reason", "action")):
            raise ValueError("每条诊断需包含结论、依据和建议")
        refs = item.get("tasks")
        if not isinstance(refs, list) or not refs or not all(isinstance(t, str) and t in tasks for t in refs):
            raise ValueError("诊断需引用已接入的任务")
    with db:
        db.execute("INSERT OR REPLACE INTO diagnoses(evidence, findings) VALUES(?,?)", (key, json.dumps(items)))
