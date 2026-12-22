"""Local dispatch and event capture for Melon Board. Python 3.10+."""
import argparse
import threading
from policy_store import update_policy
import routing
from delegation.core import MAX_EXTENDED_SECONDS
from delegation import decision, diagnostics, sessions
from analytics import worker, advisor
import coding
import base64
import json
import re
import os
from contextlib import closing
from functools import partial
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from scoring import assess, rankings, filter_reports
from strategy import SCHEMA as POLICY_SCHEMA, strategy, save_review, policy_snapshot

DEFAULT = Path(__file__).resolve().parent / "data" / "events.db"
SCHEMA = sessions.SCHEMA + decision.SCHEMA + coding.SCHEMA + advisor.SCHEMA + """
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY, task TEXT NOT NULL, work TEXT NOT NULL,
  run TEXT NOT NULL, kind TEXT NOT NULL, tool TEXT NOT NULL,
  at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS model_choices (seq INTEGER PRIMARY KEY, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_engines (run TEXT PRIMARY KEY, engine TEXT);
CREATE TABLE IF NOT EXISTS run_routes (
  run TEXT PRIMARY KEY, stage TEXT, requested TEXT, thread TEXT
);
CREATE TABLE IF NOT EXISTS run_resolutions (run TEXT PRIMARY KEY, details TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_controls (run TEXT PRIMARY KEY, extra INTEGER, stop INTEGER);
CREATE TABLE IF NOT EXISTS event_timeouts (seq INTEGER PRIMARY KEY, policy TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage_counts (seq INTEGER PRIMARY KEY, counts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS event_reasons (seq INTEGER PRIMARY KEY, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS event_diagnostics (
  seq INTEGER PRIMARY KEY, phase TEXT, code TEXT, origin TEXT, memo TEXT,
  at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS run_prompts (run TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assessments (task TEXT PRIMARY KEY, through_seq INTEGER, report TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_titles (task TEXT PRIMARY KEY, title TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS work_titles (task TEXT NOT NULL, work TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY (task, work));
CREATE TABLE IF NOT EXISTS task_projects (task TEXT PRIMARY KEY, project TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS project_titles (project TEXT PRIMARY KEY, title TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS takeovers (run TEXT PRIMARY KEY, reason TEXT NOT NULL,
  at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE INDEX IF NOT EXISTS run_events ON events(run,seq);
"""
UI = Path(__file__).resolve().parent / "ui"
TITLE_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def connect(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=0.5)
    db.executescript(SCHEMA + POLICY_SCHEMA + worker.SCHEMA)
    return db


def failure_reason(problems):
    # Never persist raw tool arguments, paths or exception text.
    labels = {"超时": "委派超时，需核对已执行的操作", "存在被拒绝的操作": "操作被拒绝",
              "缺少读取记录": "未完成指定文件读取", "未完成指定工具调用": "未完成指定工具调用",
              "步骤失败 read_file": "文件读取失败", "步骤失败": "工具步骤失败",
              "找不到指定的历史会话": "无法恢复指定会话", "未收到最终 result": "未收到最终结果",
              "最终回答为空": "没有收到回答", "最终状态未成功": "执行未成功"}
    counts = {}
    for problem in problems if isinstance(problems, list) else []:
        if isinstance(problem, str):
            for prefix, label in labels.items():
                if problem.startswith(prefix):
                    counts[label] = counts.get(label, 0) + 1
                    break
    return "，".join(label if n == 1 else f"{label} {n} 次" for label, n in counts.items())


def timeout_policy(data):
    if not isinstance(data, dict):
        return None
    values = {k: data.get(k) for k in ("idle_seconds", "deadline_seconds", "max_seconds")}
    if not all(type(v) is int and 0 < v <= 2**53 - 1 for v in values.values()):
        return None
    if not values["idle_seconds"] <= values["deadline_seconds"] <= values["max_seconds"]:
        return None
    for key in ("grace_seconds", "extra_seconds", "version"):
        if type(data.get(key)) is int and 0 <= data[key] <= 2**53 - 1:
            values[key] = data[key]
    for key in ("grace_used", "controllable"):
        if type(data.get(key)) is bool:
            values[key] = data[key]
    if data.get("mode") in ("fixed", "dynamic"):
        values["mode"] = data["mode"]
    if data.get("profile") in ("review", "implement", "complex", "assets"):
        values["profile"] = data["profile"]
    if data.get("reason") in ("idle", "limit", "stopped"):
        values["reason"] = data["reason"]
    return values


def append(db, key, kind, tool="", selected_model=None, usage=None, reason=None, timeout=None, *,
           internal=None, project=None, phase=None, failure_code=None, require_plan=False, resolution=None, session=None):
    with db:
        event = db.execute("INSERT INTO events(task,work,run,kind,tool) VALUES(?,?,?,?,?)",
                   (*key, kind, tool))
        if kind == "start":
            if session:
                sessions.bind(db, key, resolution, session)
            work = decision.record_run(db, *key, author=internal.get("author") if internal else None,
                                       require_plan=require_plan)
            if work and "binding" in work and resolution is None:
                raise ValueError("评分计划仅支持内置派发")
            if resolution:
                if work:
                    routing.check_plan(work, resolution)
                    if "binding" in work and work["binding"].get("reviewRoute") != (internal or {}).get("reviewRoute"):
                        raise ValueError("受控审核路由与评分计划不符，请重新绑定")
                db.execute("INSERT INTO run_resolutions VALUES(?,?)", (key[2], json.dumps(resolution)))
            if work and "binding" in work:
                decision.check_dependencies(db, key[0], key[1])
            if project:
                db.execute("INSERT OR IGNORE INTO task_projects VALUES(?,?)", (key[0], project))
        if phase or failure_code:
            db.execute("INSERT INTO event_diagnostics(seq,phase,code,origin) VALUES(?,?,?,?)",
                       (event.lastrowid, phase, failure_code, "runtime"))
        if reason:
            db.execute("INSERT INTO event_reasons VALUES(?,?)", (event.lastrowid, reason))
        if timeout:
            db.execute("INSERT INTO event_timeouts VALUES(?,?)", (event.lastrowid, json.dumps(timeout)))
        if usage:
            db.execute("INSERT INTO usage_counts VALUES(?,?)", (event.lastrowid, json.dumps(usage)))
        if selected_model:
            db.execute("INSERT INTO model_choices VALUES(?,?)", (event.lastrowid, selected_model))


def assign_project(db, task, project, title=None):
    with db:
        if not db.execute("SELECT 1 FROM events WHERE task=?", (task,)).fetchone():
            raise ValueError("任务不存在")
        db.execute("INSERT OR REPLACE INTO task_projects VALUES(?,?)", (task, project))
        if title:
            db.execute("INSERT OR REPLACE INTO project_titles VALUES(?,?)", (project, title))


def takeover(db, run, reason):
    # Delivery is a separate decision. Keep the original run intact.
    with db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute("""SELECT run, kind FROM events WHERE (task,work) =
            (SELECT task,work FROM events WHERE run=? LIMIT 1) ORDER BY seq DESC LIMIT 1""", (run,)).fetchone()
        if not latest or latest[0] != run or latest[1] not in ("failed", "rejected"):
            raise ValueError("仅可接管分工最近一次未完成或验收未通过的委派")
        if not db.execute("INSERT OR IGNORE INTO takeovers(run,reason) VALUES(?,?)", (run, reason)).rowcount:
            raise ValueError("已登记接管")


def capture(path, task, work, command, source=None, project=None, *, internal=None, legacy=False, require_plan=False, session=None):
    if internal and internal["role"] == "reviewer":
        session = None
    run = uuid.uuid4().hex
    key = task, work, run
    db = None
    outcome = None
    failure = fault = None
    initialized = False
    codex = len(command) > 1 and command[1] == str(routing.delegate_script("codex"))
    selected_model = None
    usage = None
    timeout = None
    try:
        resolution = None
        if require_plan or internal:
            command, resolution = routing.preflight(command, policy_path(path))
        db = connect(path)
        append(db, key, "start", internal=internal, project=project, require_plan=require_plan,
               resolution=resolution, session=session)
        if codex:
            with db:
                db.execute("INSERT INTO run_engines VALUES(?,?)", (run, "Codex"))
        print("run_id=" + run, file=sys.stderr)
    except (OSError, sqlite3.Error, ValueError) as exc:
        if db is not None:
            db.close()
        if isinstance(exc, ValueError):
            raise
        raise ValueError(f"采集未启动，已取消派发 ({type(exc).__name__})") from exc

    if internal is not None:
        internal["run"] = run
        if internal["role"] == "author":
            with db:
                db.execute("INSERT INTO code_reviews(author) VALUES(?)", (run,))
        else:
            with db:
                db.execute("UPDATE code_reviews SET reviewer=? WHERE author=?", (run,internal["author"]))
    if internal is None and db is not None and source is not None:
        prompt = source.read()
        source.seek(0)
        try:
            with db:
                db.execute("INSERT INTO run_prompts VALUES(?,?)", (run, prompt.decode("utf-8")))
        except (UnicodeDecodeError, sqlite3.Error) as exc:
            print("提示词未留存", type(exc).__name__, file=sys.stderr)

    def record(kind, tool="", reason=None, *, phase=None, fault=None):
        nonlocal db
        if db is not None:
            try:
                append(db, key, kind, tool, selected_model, usage, reason, timeout,
                       phase=phase, failure_code=fault)
            except sqlite3.Error as exc:
                print("采集中断", type(exc).__name__, file=sys.stderr)
                db.close()
                db = None

    try:
        env = dict(os.environ, MELON_BOARD_POLICY=str(policy_path(path)))
        env.pop("MELON_BOARD_SESSION", None)
        binding = session.get("binding") if session else None
        if binding:
            env["MELON_BOARD_SESSION"] = json.dumps(binding)
        if db is not None:
            env.update(MELON_BOARD_DB=str(path.resolve()), MELON_BOARD_RUN=run)
        with subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE, env=env) as child:
            for line in child.stdout:
                if internal is None:
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()
                try:
                    data = json.loads(line)
                except (ValueError, UnicodeError):
                    print("忽略非 JSON 输出", file=sys.stderr)
                    continue
                if not isinstance(data, dict):
                    continue
                event = data.get("event")
                if outcome is not None or (event == "init" and initialized):
                    outcome = False
                    fault = "protocol"
                    failure = "执行器重复或冲突的终态"
                    continue
                phase = data.get("phase") if data.get("phase") in diagnostics.PHASES else None
                policy = timeout_policy(data.get("timeout"))
                if policy:
                    previous, timeout = timeout, policy
                    if event == "timeout_update":
                        added = timeout.get("extra_seconds", 0) - (previous or {}).get("extra_seconds", 0)
                        timeout["update"] = f"人工延时 {added//60} 分钟" if added else "触发一次宽限"
                if event == "init" or (not initialized and event in ("result", "error")):
                    if db is not None:
                        engine = data.get("engine")
                        with db:
                            if binding and event == "init":
                                try:
                                    sessions.observe(db, run, binding, data)
                                except ValueError as exc:
                                    outcome, fault, failure = False, "protocol", str(exc)
                                    continue
                            if engine == "claude" and data.get("stage") in routing.PATCHES:
                                db.execute("INSERT OR IGNORE INTO code_reviews(author) VALUES(?)", (run,))
                            if engine in ("claude", "codex"):
                                db.execute("INSERT OR REPLACE INTO run_engines VALUES(?,?)",
                                           (run, routing.ENGINES[engine]))
                            observed = data.get("model")
                            if resolution and event == "init" and isinstance(engine, str) and engine in routing.ENGINES:
                                resolution["observedEngine"] = engine
                                if isinstance(observed, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", observed):
                                    resolution["observed"] = observed
                                db.execute("UPDATE run_resolutions SET details=? WHERE run=?",
                                           (json.dumps(resolution), run))
                            # Thread IDs are opaque. Do not persist raw CLI messages or paths.
                            fields = [data.get(k) for k in ("stage", "requested_model", "thread_id")]
                            labels = [v if isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", v)
                                      else None for v in fields]
                            if binding:
                                labels[2] = None
                            if any(labels):
                                db.execute("INSERT OR REPLACE INTO run_routes VALUES(?,?,?,?)", (run, *labels))
                if event == "init":
                    initialized = True
                    record("init", phase=phase or "waiting")
                elif event in ("step_update", "timeout_update"):
                    tool = data.get("tool")
                    record("step", tool if tool in ("read_file", "list_dir", "grep_search") else "", phase=phase)
                elif event == "result":
                    if internal is not None:
                        internal["response"] = data.get("response")
                    failure = failure_reason(data.get("problems"))
                    fault = data.get("failure_code")
                    if not initialized and not fault:
                        fault = "protocol"
                    if timeout and timeout.get("reason") == "stopped":
                        failure = "人工停止，需核对已执行的操作"
                    elif timeout and timeout.get("reason"):
                        failure = ("无有效进展，委派超时" if timeout["reason"] == "idle"
                                   else "已达到委派总时限") + "，需核对已执行的操作"

                    raw = data.get("usage")
                    if isinstance(raw, dict):
                        usage = {k: raw[k] for k in ("input_tokens", "output_tokens", "thinking_tokens",
                                                      "cache_read_tokens", "total_tokens")
                                 if type(raw.get(k)) is int and 0 <= raw[k] <= 2**53 - 1}
                    label = data.get("selected_model")
                    if isinstance(label, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,79}", label):
                        selected_model = label
                    outcome = (initialized and not fault and not (timeout and timeout.get("reason"))
                               and not data.get("problems") and data.get("status") == "SUCCESS"
                               and data.get("outcome") == "待复核" and data.get("exit_code") == 0)
                elif event == "error":
                    fault = data.get("failure_code")
                    outcome = False
            code = child.wait()
    except OSError:
        record("failed", fault="launch")
        if db is not None:
            db.close()
        raise
    if code or outcome is False:
        fault = diagnostics.failure_code(timeout, fault, failure)
        if code and outcome is not False and fault == "unknown":
            fault = "execution"
        record("failed", fault=fault, reason=failure or (f"委派进程退出码 {code}" if code else "结果未通过委派脚本校验"))
    elif outcome:
        record("submitted")
    else:
        record("unknown", fault="protocol")
    if db is not None:
        db.close()
    # Explicit legacy scripts preserve their process status, even for non-protocol output.
    return code if legacy or code else int(outcome is not True or db is None)


def review(db, run, decision, reason=None, *, failure_code=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT task,work,kind FROM events WHERE run=? ORDER BY seq DESC LIMIT 1",
                         (run,)).fetchone()
        if not row or row[2] != "submitted":
            raise ValueError("仅待复核轮次可以验收")
        if decision == "accepted":
            coding.require_pass(db, run)
        append(db, (row[0], row[1], run), decision, reason=reason, failure_code=failure_code)


def explain(db, run, reason):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT seq,kind FROM events WHERE run=? ORDER BY seq DESC LIMIT 1", (run,)).fetchone()
        if not row or row[1] not in ("failed", "rejected"):
            raise ValueError("仅可补录未完成或验收未通过的轮次")
        try:
            db.execute("INSERT INTO event_reasons VALUES(?,?)", (row[0], reason))
        except sqlite3.IntegrityError as exc:
            raise ValueError("此轮已有原因，不能覆盖") from exc


def classify(db, run, code, memo):
    """Supplement a generic historical failure without rewriting the original evidence."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT seq,kind,policy,code,reason FROM events
            LEFT JOIN event_timeouts USING(seq) LEFT JOIN event_diagnostics USING(seq)
            LEFT JOIN event_reasons USING(seq) WHERE run=? ORDER BY seq DESC LIMIT 1""", (run,)).fetchone()
        if not row or row[1] != "failed" or code not in diagnostics.LABELS or code == "unknown":
            raise ValueError("仅可为失败轮次补录明确分类")
        if diagnostics.failure_code(json.loads(row[2]) if row[2] else None, row[3], row[4]) != "unknown":
            raise ValueError("已有明确分类，不能覆盖")
        db.execute("""INSERT INTO event_diagnostics(seq,code,origin,memo) VALUES(?,?,'lead',?)
            ON CONFLICT(seq) DO UPDATE SET code=excluded.code,origin=excluded.origin,
            memo=excluded.memo,at=excluded.at""", (row[0], code, memo))


def clean_title(value):
    text = value.strip()
    if len(text) > 10 or not value.isprintable() or not TITLE_HAN.search(text):
        raise ValueError("标题限 1–10 字符，需含汉字，不能含控制字符")
    return text


def set_title(db, task, task_title, work=None, work_title=None):
    if (work is None) != (work_title is None):
        raise ValueError("设置分工标题需同时提供分工别名和中文分工标题")
    task_title = clean_title(task_title)
    if work is not None:
        work_title = clean_title(work_title)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM events WHERE task=? LIMIT 1", (task,)).fetchone():
            raise ValueError("任务不存在")
        if work is not None and not db.execute(
                "SELECT 1 FROM events WHERE task=? AND work=? LIMIT 1", (task, work)).fetchone():
            raise ValueError("分工不存在")
        db.execute("INSERT OR REPLACE INTO task_titles VALUES(?,?)", (task, task_title))
        if work is not None:
            db.execute("INSERT OR REPLACE INTO work_titles VALUES(?,?,?)", (task, work, work_title))


def history(db):
    runs = {}
    previous = {}
    takeovers = {run: dict(reason=reason, at=at) for run, reason, at in db.execute("SELECT run,reason,at FROM takeovers")}
    for task, work, run, kind, tool, at, model, counts, reason, policy, revision, phase, code, origin, memo, when in db.execute(
            """SELECT e.task,e.work,e.run,kind,tool,e.at,label,counts,reason,policy,l.revision,
                      d.phase,d.code,d.origin,d.memo,d.at FROM events e
               LEFT JOIN model_choices USING(seq) LEFT JOIN usage_counts USING(seq)
               LEFT JOIN event_reasons USING(seq) LEFT JOIN event_timeouts USING(seq)
               LEFT JOIN event_diagnostics d USING(seq) LEFT JOIN task_run_links l ON e.run=l.run ORDER BY seq"""):
        if run not in runs:
            runs[run] = dict(task=task, work=work, run=run, events=[])
            prior, version = previous.get((task, work), (None, None))
            if (prior and version == revision and prior not in takeovers and kind == "start"
                    and runs[prior]["events"][-1]["kind"] in ("failed", "rejected")):
                runs[run]["retryOf"] = prior
            previous[task, work] = run, revision
        event = dict(kind=kind, tool=tool, at=at)
        if reason:
            event["reason"] = reason
        if policy:
            event["timeout"] = json.loads(policy)
        if phase or kind == "start":
            event["phase"] = phase or "starting"
        if kind in ("failed", "unknown") or (kind == "rejected" and code):
            code = diagnostics.failure_code(event.get("timeout"), code, reason)
            event["failure"] = dict(code=code, label=diagnostics.LABELS[code], origin=origin or "legacy")
            if origin == "lead":
                event["failure"].update(memo=memo, at=when)
        if counts:
            event["usage"] = json.loads(counts)
        if model:
            event["selected_model"] = model
        runs[run]["events"].append(event)
    for run,parent,action,reason in db.execute("SELECT run,parent,action,reason FROM run_sessions"):
        runs[run]["session"] = dict(parent=parent, action=action, label=sessions.LABELS[action], reason=reason)
    for run,details in db.execute("SELECT run,details FROM run_resolutions"):
        runs[run]["resolution"] = json.loads(details)
    for run,engine in db.execute("SELECT run,engine FROM run_engines"):
        runs[run]["engine"] = engine
    for run, stage, model, thread in db.execute("SELECT * FROM run_routes"):
        runs[run]["route"] = dict(stage=stage, requested=model, thread=thread)
    for author,reviewer,rev,verdict in db.execute("SELECT author,reviewer,rev,verdict FROM code_reviews"):
        runs[author]["audit"] = dict(reviewer=reviewer,rev=rev,verdict=verdict)
        if reviewer:
            runs[reviewer]["reviews"] = author
            runs[author]["audit"]["verified"] = bool(
                rev and reviewer != author and runs[reviewer]["task"] == runs[author]["task"]
                and runs[reviewer]["events"][-1]["kind"] == "accepted")
    for run, work, plan in db.execute("""SELECT l.run,l.work,d.plan FROM task_run_links l
            JOIN task_decisions d USING(task,revision)"""):
        role = json.loads(plan)["works"].get(work, {}).get("role")
        if role:
            runs[run]["role"] = role
    reports = dict(db.execute(
        "SELECT a.task, a.report FROM assessments a JOIN events e ON e.task=a.task "
        "GROUP BY a.task HAVING MAX(e.seq)=a.through_seq"))
    task_titles = dict(db.execute("SELECT task, title FROM task_titles"))
    work_titles = {(t, w): title for t, w, title in db.execute("SELECT task, work, title FROM work_titles")}
    projects = {t: (k, title or k) for t, k, title in db.execute(
        "SELECT task, project, title FROM task_projects LEFT JOIN project_titles USING(project)")}
    for r in runs.values():
        if r["task"] in projects:
            r["project"], r["projectTitle"] = projects[r["task"]]
        if r["run"] in takeovers:
            r["takeover"] = takeovers[r["run"]]
        if r["task"] in task_titles:
            r["taskTitle"] = task_titles[r["task"]]
        if (r["task"], r["work"]) in work_titles:
            r["workTitle"] = work_titles[(r["task"], r["work"])]
        if r["task"] in reports:
            r["assessment"] = json.loads(reports.pop(r["task"]))
    return filter_reports(list(runs.values()))


def evaluate(db, task, report):
    with db:
        db.execute("BEGIN IMMEDIATE")
        runs = [r for r in history(db) if r["task"] == task]
        result = assess(runs, report)
        db.execute("INSERT OR REPLACE INTO assessments "
                   "SELECT ?,MAX(seq),? FROM events WHERE task=?", (task, json.dumps(result), task))
    return result


def policy_path(path):
    if path.resolve() == DEFAULT.resolve():
        return Path.home()/".config/melon-board/timeouts.db"
    return path.resolve().with_suffix(".timeouts.db")


def dashboard(db, runs):
    documents = [decision.view(db, row["task"]) for row in decision.summary(db)] if db else []
    name = db.execute("PRAGMA database_list").fetchone()[2] if db else None
    snapshot = policy_snapshot(policy_path(Path(name)) if name else None)
    state = strategy(db, runs, snapshot)
    analysis = worker.latest(db) if db else None
    if db:
        state["optimization"] = advisor.advice(db, state, analysis)
    return dict(runs=runs, rankings=rankings(runs), strategy=state,
                documents=documents, analysis=analysis)


def page(runs, live=False, db=None):
    """Embed escaped data last, outside the Vue template."""
    payload = json.dumps(dict(live=live, **dashboard(db, runs)), ensure_ascii=False).replace("<", "\\u003c")
    template = (UI / "canvas.html").read_text(encoding="utf-8")
    icon = "data:image/svg+xml;base64," + base64.b64encode((UI / "favicon.svg").read_bytes()).decode("ascii")
    vendor = UI / "vendor"
    vue = (vendor / "vue-3.5.46.js").read_text(encoding="utf-8")
    license_text = (vendor / "LICENSE").read_text(encoding="utf-8")
    app = (UI / "canvas.js").read_text(encoding="utf-8")
    editor = "\n".join((UI / name).read_text(encoding="utf-8") for name in ("policy-editor.js","model-editor.js"))
    styles = "\n".join((UI / name).read_text(encoding="utf-8") for name in ("canvas.css", "policy-editor.css", "model-editor.css"))
    return (template.replace("__ICON__", icon)
            .replace("/* VUE */", f"/*{license_text}*/\n{vue}")
            .replace("/* APP */", app.replace("/* POLICY EDITOR */", editor))
            .replace("/* CSS */", styles)
            .replace("__DATA__", payload))


def control(db, body):
    run, minutes = body.get("run"), body.get("minutes")
    if not isinstance(run, str) or not re.fullmatch("[a-f0-9]{32}", run) or type(minutes) is not int or minutes not in (0, 5, 10):
        raise ValueError("无效的控制请求")
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT kind,policy FROM events LEFT JOIN event_timeouts USING(seq) "
                         "WHERE run=? ORDER BY seq DESC LIMIT 1", (run,)).fetchone()
        if not row or row[0] not in ("init", "step") or not row[1]:
            raise RuntimeError("任务不在执行中")
        timer = json.loads(row[1])
        fixed = timer.get("mode") == "fixed" if "mode" in timer else timer["idle_seconds"] == timer["max_seconds"]
        if not timer.get("controllable") or "extra_seconds" not in timer or (minutes and fixed):
            raise RuntimeError("本轮不支持该操作")
        extra = timer["extra_seconds"]
        previous = db.execute("SELECT extra,stop FROM run_controls WHERE run=?", (run,)).fetchone()
        if previous and (previous[1] or (minutes and previous[0] != extra)):
            raise RuntimeError("请求已发送，请等待脚本响应")
        if minutes and (type(body.get("extra")) is not int or body["extra"] != extra
                        or timer["max_seconds"] + minutes*60 > MAX_EXTENDED_SECONDS):
            raise RuntimeError("时限有更新或已达 24 小时上限")
        db.execute("INSERT OR REPLACE INTO run_controls VALUES(?,?,?)", (run, extra + minutes*60, int(not minutes)))
    return {"pending": True}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if (self.path not in ("/policy", "/routes", "/control", "/apply-draft") or self.headers.get("Host") != host
                or self.headers.get("Origin") != "http://" + host or self.headers.get("X-Board-Action") != "1"
                or self.headers.get_content_type() != "application/json"):
            self.send_error(403)
            return
        status = 200
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError("请求长度无效")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("请求格式无效")
            if self.path == "/routes":
                if set(body) != {"version", "routes"} or type(body["version"]) is not int:
                    raise ValueError("模型策略字段无效")
                path = policy_path(self.server.path).with_suffix(".routes.db")
                policy = routing.routes(path)
                if body["version"] != policy["version"]:
                    raise RuntimeError("策略版本已变化，请刷新")
                routing.save(path, policy, body["routes"])
                result = routing.routes(path)
            elif self.path == "/apply-draft":
                with closing(connect(self.server.path)) as db:
                    frame = dashboard(db, history(db))
                    result = advisor.apply_draft(db, frame["strategy"], frame["analysis"],
                                                 policy_path(self.server.path), body)
            elif self.path == "/control":
                with closing(connect(self.server.path)) as db:
                    result = control(db, body)
            elif self.path == "/policy":
                if set(body) not in ({"version", "profiles"}, {"version", "rollback"}):
                    raise ValueError("策略字段无效")
                result = update_policy(policy_path(self.server.path), body.pop("version"), **body)
        except (ValueError, RuntimeError) as exc:
            status, result = (409 if isinstance(exc, RuntimeError) else 400), {"error": str(exc)}
        except (sqlite3.Error, OSError):
            status, result = 503, {"error": "本机数据库不可用，请检查权限或稍后重试"}
        payload = json.dumps(result).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        prompt = re.fullmatch(r"/prompt/([0-9a-f]{32})", self.path)
        if (self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                or (self.path not in ("/", "/events") and not (prompt and self.headers.get("X-Board-Prompt") == "1"))):
            self.send_error(404)
            return
        db = connect(self.server.path)
        try:
            mime = "application/json"
            if prompt:
                row = db.execute("SELECT body FROM run_prompts WHERE run=?", prompt.groups()).fetchone()
                body = json.dumps(row[0] if row else None, ensure_ascii=False).encode()
            else:
                runs = history(db)
                if self.path == "/events":
                    body = json.dumps(dashboard(db, runs)).encode()
                else:
                    body, mime = page(runs, live=True, db=db).encode(), "text/html"
        finally:
            db.close()
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def alias(value):
    if not re.fullmatch(r"[\w-]{1,48}", value):
        raise argparse.ArgumentTypeError("别名限 1–48 个字母、汉字、数字、下划线或短横线")
    return value


def short_reason(value):
    if not 1 <= len(value.strip()) <= 240 or not value.isprintable():
        raise argparse.ArgumentTypeError("请提供 1–240 字的单行脱敏说明")
    return value.strip()


def dispatch(args, parser):
    from projects import detect_project

    if os.environ.get("MELON_BOARD_CODEX_CHILD") == "1":
        parser.error("Codex 子会话不能继续委派")
    # An explicit legacy script keeps its original protocol, including draft-only stages.
    legacy = args.action == "run" and args.args and not args.args[0].startswith("-")
    script = Path(args.args.pop(0)) if legacy else routing.delegate_script()
    builtin = args.action == "run" and not legacy
    session = None

    if args.action == "run":
        # Never interpret flags belonging to the local test command as routing options.
        probe = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        probe.add_argument("--cwd", type=Path, required=not legacy)
        if not legacy:
            probe.add_argument("--engine", action="append", choices=routing.ENGINES, default=[])
        probe.add_argument("--stage", action="append", default=[])
        probe.add_argument("--check", nargs=argparse.REMAINDER)
        options, _ = probe.parse_known_args(args.args)
        args.cwd = options.cwd
        if not legacy:
            if not options.stage:
                with closing(connect(args.db)) as db:
                    stage = decision.bound_stage(db, args.task, args.work)
                if stage:
                    args.args[:0] = ["--stage", stage]
                    options.stage = [stage]
            if len(options.engine) > 1:
                parser.error("每轮只能指定一个 --engine")
            if options.engine:
                script = routing.delegate_script(options.engine[0])
                if options.engine == ["codex"] and (args.save_prompt or options.stage not in (["review"],["design"])):
                    parser.error("Codex 仅支持显式 review 或 design 且不支持 --save-prompt")
            if len(options.stage) > 1:
                parser.error("每轮只能指定一个 --stage")
            if options.stage and options.stage[0] in routing.PATCHES:
                if args.save_prompt:
                    parser.error("受控编码不支持 --save-prompt")
                patch = argparse.ArgumentParser(prog="board.py run TASK WORK", allow_abbrev=False)
                coding.add_options(patch)
                patch.parse_args(args.args, namespace=args)
                args.action = "code"
            elif options.check is not None:
                parser.error("--check 仅适用于 small、unit、fix")
            elif options.engine != ["codex"]:
                # Reject abbreviations and unknown options before opt-in prompt capture.
                from delegation.delegate import make_parser
                parsed = make_parser().parse_args(args.args)
                if parsed.conversation:
                    parser.error("请使用 run --recover RUN 续接看板轮次")
                args.edit = parsed.edit
                args.read = parsed.require_read
                args.tools = parsed.require_tool

    if not script.is_file():
        parser.error(f"找不到委派脚本 {script}，请检查安装位置")
    root = getattr(args, "project_root", None) or args.cwd
    if not args.project and root:
        args.project = detect_project(root)
    if builtin or legacy:
        session = sessions.request(args, root, legacy)
    capture_run = partial(capture, require_plan=builtin, session=session)
    if args.action == "code":
        with closing(connect(args.db)) as db:
            try:
                return coding.execute(db, args, capture_run, review,
                                      model_path=policy_path(args.db).with_suffix(".routes.db"))
            except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                parser.error(str(exc))

    command = [sys.executable, str(script), *args.args]
    if args.save_prompt:
        with tempfile.TemporaryFile() as source:
            source.write(sys.stdin.buffer.read())
            source.seek(0)
            return capture_run(args.db, args.task, args.work, command, source, args.project, legacy=legacy)
    return capture_run(args.db, args.task, args.work, command, project=args.project, legacy=legacy)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT)
    sub = parser.add_subparsers(dest="action", required=True)
    analysis = sub.add_parser("analyze", help="查看本地后台分析，过期结果不可用于改派")
    analysis.add_argument("--refresh", action="store_true", help="同步重算最新本地快照")
    decision.add_parser(sub)
    coding.add_parser(sub,alias)
    run = sub.add_parser("run", help="发起委派，使用内置执行器",
                         usage="%(prog)s [看板选项] task work --cwd DIR --stage STAGE [委派参数]",
                         epilog="small、unit、fix 走独立审核，必须指定 --edit FILE 和末尾的 --check COMMAND。"
                                "只读文本复核可用 --engine codex --model MODEL。")
    sessions.options(run)
    recovery = sub.add_parser("recovery", help="查看异常恢复建议，不启动执行端")
    recovery.add_argument("run")
    run.add_argument("--project", type=alias)
    run.add_argument("--project-root", type=Path)
    group = sub.add_parser("project")
    group.add_argument("task", type=alias)
    group.add_argument("project", type=alias)
    group.add_argument("--title", type=short_reason)
    delivered = sub.add_parser("takeover")
    delivered.add_argument("run")
    delivered.add_argument("reason", type=short_reason)
    run.add_argument("--save-prompt", action="store_true", help="在本机记录本轮标准输入中的委派提示词")
    run.add_argument("task", type=alias)
    run.add_argument("work", type=alias)
    run.add_argument("args", nargs=argparse.REMAINDER, help="执行器参数，旧版可在参数前显式指定脚本路径")
    check = sub.add_parser("review")
    check.add_argument("run")
    check.add_argument("decision", choices=["accepted", "rejected"])
    check.add_argument("--reason", type=short_reason)
    note = sub.add_parser("explain")
    note.add_argument("run")
    note.add_argument("reason", type=short_reason)
    cause = sub.add_parser("classify", help="补录未分类的失败原因，保留原始事件")
    cause.add_argument("run")
    cause.add_argument("code", choices=sorted(diagnostics.LABELS.keys() - {"unknown"}))
    cause.add_argument("--reason", required=True, type=short_reason)
    grade = sub.add_parser("assess")
    grade.add_argument("task", type=alias)
    label = sub.add_parser("title")
    label.add_argument("task", type=alias)
    label.add_argument("task_title")
    label.add_argument("work", nargs="?", type=alias)
    label.add_argument("work_title", nargs="?")
    sub.add_parser("recommend")
    sub.add_parser("suggest", help="查看当前证据支持的策略草稿")
    diagnose = sub.add_parser("diagnose")
    diagnose.add_argument("--model", choices=["qwen3.8-flash"], help="授权使用千问订阅对匿名模型对照做独立诊断")
    sub.add_parser("snapshot")
    sub.add_parser("serve").add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.action in ("run", "code"):
        try:
            return dispatch(args, parser)
        except ValueError as exc:
            parser.error(str(exc))
    if args.action == "suggest" or (args.action == "diagnose" and args.model):
        import model_catalog
        routing.CATALOG = model_catalog.discover()
    db = connect(args.db)
    try:
        if args.action == "analyze":
            if args.refresh:
                worker.refresh(db, history)
            print(json.dumps(worker.latest(db), ensure_ascii=False, indent=2))
        elif args.action == "recovery":
            try:
                action, reason = sessions.advice(db, args.run)
                print(json.dumps(dict(action=action, reason=reason), ensure_ascii=False))
            except ValueError as exc:
                parser.error(str(exc))
        elif args.action == "task":
            try:
                decision.execute(db, args, model_path=policy_path(args.db).with_suffix(".routes.db"))
                if args.task_action == "close":
                    worker.schedule(args.db)
            except (ValueError, OSError) as exc:
                parser.error(str(exc))
        elif args.action in ("project", "takeover"):
            try:
                if args.action == "project":
                    assign_project(db, args.task, args.project, args.title)
                else:
                    takeover(db, args.run, args.reason)
            except ValueError as exc:
                parser.error(str(exc))
        elif args.action in ("review", "explain", "classify"):
            try:
                if args.action == "classify":
                    classify(db, args.run, args.code, args.reason)
                elif args.action == "explain":
                    explain(db, args.run, args.reason)
                else:
                    review(db, args.run, args.decision, args.reason)
            except ValueError as exc:
                parser.error(str(exc))
        elif args.action == "assess":
            try:
                result = evaluate(db, args.task, json.load(sys.stdin))
            except ValueError as exc:
                parser.error(str(exc))
            worker.schedule(args.db)
            print(result["score"])
        elif args.action == "title":
            try:
                set_title(db, args.task, args.task_title, args.work, args.work_title)
            except ValueError as exc:
                parser.error(str(exc))
        elif args.action == "recommend":
            print(json.dumps(rankings(history(db)), ensure_ascii=False, indent=2))
        elif args.action == "suggest":
            opt = dashboard(db, history(db))["strategy"]["optimization"]
            print(json.dumps(dict(key=opt["key"], drafts=opt["drafts"]), ensure_ascii=False, indent=2))
        elif args.action == "diagnose" and args.model:
            try:
                result = advisor.diagnose(db, args.model, lambda: dashboard(db, history(db)))
                print(json.dumps(result, ensure_ascii=False, indent=2))
            except ValueError as exc:
                parser.error(str(exc))
        elif args.action == "snapshot":
            print(page(history(db), db=db))
        elif args.action == "diagnose":
            try:
                save_review(db, history(db), json.load(sys.stdin), policy_snapshot(policy_path(args.db)))
            except ValueError as exc:
                parser.error(str(exc))
    finally:
        db.close()
    if args.action == "serve":
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.path = args.db
            threading.Thread(target=routing.sync, daemon=True).start()
            print(f"http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
