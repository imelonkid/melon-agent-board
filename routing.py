"""Local model choices. Only explicit saves change dispatch."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

FLAGSHIPS = {"qwen4-max", "deepseek-v4-pro"}
PATCHES = {"small":"小型编码","unit":"单元测试","fix":"局部修复"}
LABELS = dict(product="产品规划", prototype="原型设计", design="技术方案", architecture="架构设计",
              implement="常规编码", complex="复杂实现", maintenance="日常维护", review="独立审查",
              rework="返工修复", escalate="疑难诊断", takeover="疑难接管", acceptance="产品验收", **PATCHES)
LEAD = {"product", "prototype", "takeover", "acceptance"}
CATALOG = dict(agy=[], codex=[], claude=[], errors={}, at=None, codexAt=None)
SUGGEST_LOCK = threading.Lock()


def codex_models():
    # Keep stdin open through model/list. Closing it immediately drops pending RPCs.
    with tempfile.TemporaryDirectory() as cwd, subprocess.Popen(
            ["codex","app-server"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True) as proc:
        timer = threading.Timer(20, proc.kill)
        timer.start()
        try:
            for message in (dict(method="initialize",id=1,params=dict(clientInfo=dict(name="melon-board", version="1"))),
                            dict(method="initialized"),dict(method="model/list",id=2,params=dict(limit=100))):
                print(json.dumps(message), file=proc.stdin, flush=True)
            for line in proc.stdout:
                msg = json.loads(line)
                if msg.get("id")==2:
                    return [m["id"] for m in msg["result"]["data"] if not m.get("hidden")
                            and re.fullmatch(r"gpt-[a-z0-9.-]+",m["id"])]
        finally:
            timer.cancel()
            proc.terminate()
    return []


def sync():
    global CATALOG
    from model_catalog import discover
    while True:
        data = discover()
        try:
            choices = codex_models()
        except (OSError, ValueError, KeyError):
            choices = []
        if choices:
            data["codex"] = choices
            data["errors"].pop("codex", None)
            data["codexSource"] = "Codex CLI · model/list"
        else:
            data["errors"]["codex"] = "实时目录不可用，显示本机缓存"
        for key in ("codex","agy","claude"):
            if not data[key]:
                data["errors"].setdefault(key, "目录不可用，请检查本机配置")
        data["at"] = datetime.now(timezone.utc).isoformat()
        CATALOG = data
        threading.Event().wait(6*3600)


def routes(path, presets):
    models = CATALOG
    defaults = {k:"codex/current" if k in LEAD else "agy/"+presets[k] for k in LABELS if k not in PATCHES}
    defaults.update({k:"claude/"+("deepseek-v4-pro" if k=="fix" else "qwen4-max") for k in PATCHES})
    options = {}
    for k in LABELS:
        if k in PATCHES:
            options[k] = ["claude/"+v for v in models["claude"] if v in FLAGSHIPS]
            continue
        options[k] = (["codex/current"] + ["codex/"+v for v in models["codex"]] if k in LEAD
                      else ["agy/"+v for v in models["agy"]])
        if k in ("review", "escalate", "design", "architecture"):
            options[k] += ["claude/"+v for v in models["claude"]]
    history = []
    if path.exists():
        with closing(sqlite3.connect(path)) as db:
            history = [dict(version=v,routes={**defaults, **json.loads(r)}) for v,r in
                       db.execute("SELECT version,routes FROM model_versions ORDER BY version DESC")]
    history.append(dict(version=0,routes=defaults))
    return dict(**history[0],history=history,labels=LABELS,options=options,catalog=models)


def validate(policy, values):
    if not isinstance(values,dict) or values.keys()!=LABELS.keys():
        raise ValueError("阶段不完整")
    for k,v in values.items():
        if v != policy["routes"][k] and v not in policy["options"][k]:
            raise ValueError(f"{LABELS[k]}的模型不在当前可选目录内")


def save(path, policy, values):
    validate(policy, values)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS model_versions(version INTEGER PRIMARY KEY,routes TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT coalesce(max(version),0) FROM model_versions").fetchone()[0]!=policy["version"]:
            raise RuntimeError("策略版本已变化，请刷新")
        db.execute("INSERT INTO model_versions(routes) VALUES(?)",(json.dumps(values),))


class SuggestionError(Exception):
    """Sanitized upstream error exposed by the local HTTP handler."""
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def read_suggestion(proc, policy):
    from diagnosis import parse_suggestion
    try:
        event = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        raise SuggestionError("未收到千问委派结果，请检查本机 Claude Code。") from None
    if not isinstance(event,dict):
        raise SuggestionError("千问委派结果格式异常。")
    if (event.get("timeout") or {}).get("reason") in ("idle","limit"):
        raise SuggestionError("千问诊断超时，请稍后重试。",504)
    if proc.returncode or event.get("status","SUCCESS")!="SUCCESS":
        raise SuggestionError("千问请求未完成，请检查 Claude Code 与订阅环境。")
    try:
        result = parse_suggestion(event.get("response"))
        values = {**policy["routes"],**result["routes"]}
        validate(policy,values)
    except ValueError as exc:
        raise SuggestionError(f"千问建议不可用，{exc}。未修改配置。") from None
    return dict(routes=values,reason=result["reason"][:800])


def skill_root():
    home = os.environ.get("CODEX_HOME") or Path.home() / ".codex"
    return Path(home).expanduser().resolve() / "skills/antigravity-delegate"


def delegate_script():
    return skill_root() / "scripts/delegate.py"


def suggest(policy, stats, *, context=None):
    model = "qwen3.8-flash"
    if model not in policy["catalog"]["claude"]:
        raise ValueError("未找到千问推荐模型，请检查本机映射")
    script = delegate_script()
    categories = {}
    summary = [dict(group=categories.setdefault(r["category"],len(categories)+1),
                    agent=r["agent"],model=r["model"],samples=r["samples"],score=r["score"])
               for r in stats if r["eligible"]]
    payload = dict(scores=summary)
    prompt = ("只输出单个合法 JSON 对象，格式为 "
              '{"routes":{},"reason":"中文建议"}。禁止 Markdown、额外字段及未转义的换行。'
              "reason 写 2 至 4 句简明中文，给出数字依据和具体行动，不引用字段名。"
              "group 是匿名任务类型，仅同组可比。缺少依据时保留现配置。")
    if context is not None:
        payload["stats"] = context
        prompt += ("复盘超时、文件范围、返工、独立审核和用量缺口。missing 是缺少主控用量或基线的任务数，"
                   "unclassified 是无法归因的历史超时，不据此调参。勿推断费用或因果。")
    if context is None or context["comparableGroups"]:
        payload.update(routes=policy["routes"], options=policy["options"])
        prompt += ("GPT 负责产品原型、疑难接管与验收，Gemini 负责架构和主要编码，Claude Code 仅在 "
                   "small/unit/fix 用旗舰编码且须独立审核。routes 仅列出需改变的阶段到可选模型完整值的映射。")
    else:
        prompt += "没有足够的同类对比样本，routes 必须为空对象。"
    prompt += json.dumps(payload,ensure_ascii=False,separators=(",",":"))
    seconds = 150 if context is not None else 75
    if not SUGGEST_LOCK.acquire(blocking=False):
        raise RuntimeError("正在生成建议，请稍候")
    try:
        with tempfile.TemporaryDirectory() as cwd:
            proc = subprocess.run([sys.executable,str(script),"--cwd",cwd,"--engine","claude","--model",model,
                                   "--timeout",str(seconds)],input=prompt,text=True,capture_output=True,timeout=seconds+10)
        return read_suggestion(proc,policy)
    except subprocess.TimeoutExpired:
        raise SuggestionError("千问诊断超时，请稍后重试。",504) from None
    except OSError:
        raise SuggestionError("无法启动本机委派进程。",503) from None
    finally:
        SUGGEST_LOCK.release()
