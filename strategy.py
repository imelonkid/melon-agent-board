"""Local, read-only Skill inspection and evidence-bound lead reviews."""
import hashlib
import json
import os
import re
from pathlib import Path

from scoring import MIN_TASKS

SCHEMA = """
CREATE TABLE IF NOT EXISTS rule_history (
  id INTEGER PRIMARY KEY, observed TEXT DEFAULT CURRENT_TIMESTAMP, version TEXT, changes TEXT
);
CREATE TABLE IF NOT EXISTS diagnoses (
  evidence TEXT PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, findings TEXT
);
"""

# Only expose recognised clauses, never the whole local Skill or its examples.
CLAUSES = [
    ("任务授权", "仅在用户授权的项目与任务范围内委派。", "Codex 确认范围后发起"),
    ("并行协作", "多个助手同时工作时拆分文件归属。", "按文件划分责任"),
    ("只读检查", "只读默认用 `plan`。", "Antigravity · plan"),
    ("授权修改", "已获准修改时，在命令中为每个可写文件或子目录添加 `--edit 相对路径`，启用 `accept-edits`。", "Antigravity · accept-edits"),
    ("继续追问", "续问在同一项目加 `--conversation 上次的会话ID`，重申本轮范围。", "沿用指定会话"),
    ("独立验收", "核对文件、差异或测试结果，区分直接调用和阅读记录。", "Codex 核实交付物"),
    ("失败处理", "修改任务中断后先检查差异，避免重复写入。", "中断后先核对差异"),
]


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def inspect_skill(folder=None):
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    root = folder or home / "skills/antigravity-delegate"
    sources = {}
    for file in ("SKILL.md", "scripts/delegate.py"):
        try:
            sources[file] = (root / file).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            sources[file] = None
    text = sources["SKILL.md"] or ""
    script = sources["scripts/delegate.py"] or ""
    rules = []
    for name, clause, summary in CLAUSES:
        for line, value in enumerate(text.splitlines(), 1):
            if clause in value and not value.startswith("<!--"):
                rules.append(dict(name=name, summary=summary, quote=clause, line=line))
                break
    timeout = re.search(r'add_argument\("--timeout", type=int, default=(\d+)', script)
    return dict(version=digest(sources), rules=rules, threshold=MIN_TASKS,
                missing=[name for name, value in sources.items() if not value],
                timeout=int(timeout.group(1)) if timeout else None,
                cliDefault='"--mode"' in script and '"--model"' not in script and "'--model'" not in script)


def evidence_key(version, runs):
    # Display-only renames leave the observed delegation evidence unchanged.
    records = [{k: v for k, v in run.items() if k not in ("taskTitle", "workTitle")} for run in runs]
    return digest([version, records])


def strategy(db, runs, folder=None):
    result = inspect_skill(folder)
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


def save_review(db, runs, report, folder=None):
    key = evidence_key(inspect_skill(folder)["version"], runs)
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
