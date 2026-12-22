"""Trusted entry points bundled with this checkout. No discovery inside target projects."""
import json
import re
import sqlite3
import subprocess
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from delegation.policy import PATCH_MODELS, STAGE_MODELS, READ_ONLY_STAGES

ROOT = Path(__file__).resolve().parent / "delegation"
FLAGSHIPS = set(PATCH_MODELS.values())
PATCH_REVIEW = "patch_review"
PATCHES = {"small":"小型编码","unit":"单元测试","fix":"局部修复"}
ENGINES = {"agy": "Antigravity", "claude": "Claude Code", "codex": "Codex"}
SCRIPTS = {"agy": ROOT / "delegate.py", "claude": ROOT / "delegate.py",
           "codex": ROOT / "adapters/codex/run.py"}


def delegate_script(engine="agy"):
    return SCRIPTS[engine]


LABELS = dict(product="产品规划", prototype="原型设计", design="技术方案", architecture="架构设计",
              implement="常规编码", complex="复杂实现", maintenance="日常维护", review="独立审查", patch_review="受控补丁复核",
              rework="返工修复", escalate="疑难诊断", takeover="疑难接管", acceptance="产品验收", **PATCHES)
LEAD = {"product", "prototype", "takeover", "acceptance"}
CATALOG = dict(agy=[], codex=[], claude=[], errors={}, at=None, codexAt=None)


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


def routes(path, presets=STAGE_MODELS):
    models = CATALOG
    defaults = {k:"codex/current" if k in LEAD else "agy/"+presets[k] for k in LABELS if k not in PATCHES}
    defaults.update({k:"claude/"+PATCH_MODELS[k] for k in PATCHES})
    options = {}
    for k in LABELS:
        if k in PATCHES:
            options[k] = ["claude/"+v for v in models["claude"] if v in FLAGSHIPS]
            continue
        options[k] = (["codex/current"] + ["codex/"+v for v in models["codex"]] if k in LEAD
                      else ["agy/"+v for v in models["agy"]])
        if k in READ_ONLY_STAGES and k != PATCH_REVIEW:
            options[k] += ["claude/"+v for v in models["claude"]]
    history = []
    if path and path.exists():
        with closing(sqlite3.connect(path)) as db:
            history = [dict(version=v,routes={**defaults, **json.loads(r)}) for v,r in
                       db.execute("SELECT version,routes FROM model_versions ORDER BY version DESC")]
    history.append(dict(version=0,routes=defaults))
    return dict(**history[0], defaults=defaults, lead=sorted(LEAD), history=history,
                labels=LABELS, options=options, catalog=models,
                requiredReviews={stage: PATCH_REVIEW for stage in PATCHES})


def validate(policy, values):
    if not isinstance(values,dict) or values.keys()!=LABELS.keys():
        raise ValueError("阶段不完整")
    for k,v in values.items():
        if v != policy["routes"][k] and v != policy["defaults"][k] and v not in policy["options"][k]:
            raise ValueError(f"{LABELS[k]}的模型不在当前可选目录内")


def save(path, policy, values):
    validate(policy, values)
    overrides = {k:v for k,v in values.items() if v != policy["defaults"][k]}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS model_versions(version INTEGER PRIMARY KEY,routes TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT coalesce(max(version),0) FROM model_versions").fetchone()[0]!=policy["version"]:
            raise RuntimeError("策略版本已变化，请刷新")
        db.execute("INSERT INTO model_versions(routes) VALUES(?)",(json.dumps(overrides),))


def preflight(command, path):
    """Use the adapter's parser and freeze the selection before opening a child process."""
    start = 2 if command[1] == "-B" else 1
    argv = command[start+1:]
    if command[start] == str(delegate_script("codex")):
        from delegation.adapters.codex.run import request
        args, _ = request(argv)
        return command, dict(engine="codex", model=args.model, stage=args.stage, version=None,
                             reason="显式 Codex 子会话", capability="text")
    from delegation.delegate import make_parser, ADAPTERS
    from delegation.policy import resolve
    parser = make_parser()
    args = parser.parse_args(argv)
    args.cwd = args.cwd.expanduser().resolve()
    implicit = not (args.engine or args.conversation or args.model)
    resolve(args, parser, ADAPTERS, model_path=path.with_suffix(".routes.db"))
    if args.requested_model and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,99}", args.requested_model):
        raise ValueError("请提供模型标识，不支持路径或自由文本")
    if implicit:
        command = [*command, "--engine", args.engine]
        if args.requested_model:
            command += ["--model", args.requested_model]
    capability = "patch" if args.stage in PATCHES else (
        "files" if args.edit or args.require_tool or args.require_read else "text")
    return command, dict(engine=args.engine, model=args.requested_model, stage=args.stage,
                         reason=args.route_reason, version=args.route_version, capability=capability)


def check_plan(work, resolved):
    # Free-form role names are descriptive. Recognized agent IDs and model IDs bind a dispatch.
    if "binding" in work:
        binding = work["binding"]
        if binding["lead"]:
            raise ValueError("宿主职责不能通过外部轮次派发")
        if any(resolved.get(k) != binding[k] for k in ("stage", "engine", "model")):
            raise ValueError("派发与评分计划的阶段、执行端或模型不一致，请重新绑定")
    owner = work["owner"]
    agent = next((k for k, v in ENGINES.items() if owner.lower() in (k,v.lower())), None)
    if agent and agent != resolved["engine"]:
        raise ValueError("执行端与计划不一致，请核对派发参数或重新决策")
    if work.get("model") and work["model"] != resolved["model"]:
        raise ValueError("模型与计划不一致，请核对派发参数或重新决策")
    resolved.update(plannedOwner=owner, plannedModel=work.get("model"), role=work.get("role"))
