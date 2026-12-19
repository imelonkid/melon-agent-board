"""Read-only local observer for antigravity-delegate. Python 3.10+."""
import argparse
import base64
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from scoring import assess, rankings
from strategy import SCHEMA as POLICY_SCHEMA, strategy, save_review

DEFAULT = Path(__file__).resolve().parent / "data" / "events.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY, task TEXT NOT NULL, work TEXT NOT NULL,
  run TEXT NOT NULL, kind TEXT NOT NULL, tool TEXT NOT NULL,
  at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS model_choices (seq INTEGER PRIMARY KEY, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage_counts (seq INTEGER PRIMARY KEY, counts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS event_reasons (seq INTEGER PRIMARY KEY, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_prompts (run TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assessments (task TEXT PRIMARY KEY, through_seq INTEGER, report TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_titles (task TEXT PRIMARY KEY, title TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS work_titles (task TEXT NOT NULL, work TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY (task, work));
CREATE INDEX IF NOT EXISTS run_events ON events(run,seq);
"""
UI = Path(__file__).resolve().parent / "ui"
TITLE_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def connect(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=0.5)
    db.executescript(SCHEMA + POLICY_SCHEMA)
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


def append(db, key, kind, tool="", selected_model=None, usage=None, reason=None):
    with db:
        event = db.execute("INSERT INTO events(task,work,run,kind,tool) VALUES(?,?,?,?,?)",
                   (*key, kind, tool))
        if reason:
            db.execute("INSERT INTO event_reasons VALUES(?,?)", (event.lastrowid, reason))
        if usage:
            db.execute("INSERT INTO usage_counts VALUES(?,?)", (event.lastrowid, json.dumps(usage)))
        if selected_model:
            db.execute("INSERT INTO model_choices VALUES(?,?)", (event.lastrowid, selected_model))


def capture(path, task, work, command, source=None):
    run = uuid.uuid4().hex
    key = task, work, run
    db = None
    outcome = None
    failure = None
    initialized = False
    selected_model = None
    usage = None
    try:
        db = connect(path)
        append(db, key, "start")
        print("run_id=" + run, file=sys.stderr)
    except (OSError, sqlite3.Error) as exc:
        print("采集未启动", type(exc).__name__, file=sys.stderr)
        db = None

    if db is not None and source is not None:
        prompt = source.read()
        source.seek(0)
        try:
            with db:
                db.execute("INSERT INTO run_prompts VALUES(?,?)", (run, prompt.decode("utf-8")))
        except (UnicodeDecodeError, sqlite3.Error) as exc:
            print("提示词未留存", type(exc).__name__, file=sys.stderr)

    def record(kind, tool="", reason=None):
        nonlocal db
        if db is not None:
            try:
                append(db, key, kind, tool, selected_model, usage, reason)
            except sqlite3.Error as exc:
                print("采集中断", type(exc).__name__, file=sys.stderr)
                db.close()
                db = None

    try:
        with subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE) as child:
            for line in child.stdout:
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
                if event == "init":
                    initialized = True
                    record("init")
                elif event == "step_update":
                    tool = data.get("tool")
                    record("step", tool if tool in ("read_file", "list_dir", "grep_search") else "")
                elif event == "result":
                    failure = failure_reason(data.get("problems"))
                    raw = data.get("usage")
                    if isinstance(raw, dict):
                        usage = {k: raw[k] for k in ("input_tokens", "output_tokens", "thinking_tokens",
                                                      "cache_read_tokens", "total_tokens")
                                 if type(raw.get(k)) is int and 0 <= raw[k] <= 2**53 - 1}
                    label = data.get("selected_model")
                    if isinstance(label, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,79}", label):
                        selected_model = label
                    outcome = (initialized and data.get("status") == "SUCCESS"
                               and data.get("outcome") == "待复核" and data.get("exit_code") == 0)
                elif event == "error":
                    outcome = False
            code = child.wait()
    except OSError:
        record("unknown")
        raise
    if code or outcome is False:
        record("failed", reason=failure or (f"委派进程退出码 {code}" if code else "结果未通过委派脚本校验"))
    else:
        record("submitted" if outcome else "unknown")
    if db is not None:
        db.close()
    return code


def review(db, run, decision, reason=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT task,work,kind FROM events WHERE run=? ORDER BY seq DESC LIMIT 1",
                         (run,)).fetchone()
        if not row or row[2] != "submitted":
            raise ValueError("仅待复核轮次可以验收")
        append(db, (row[0], row[1], run), decision, reason=reason)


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
    for task, work, run, kind, tool, at, model, counts, reason in db.execute(
            "SELECT task,work,run,kind,tool,at,label,counts,reason FROM events LEFT JOIN model_choices USING(seq) "
            "LEFT JOIN usage_counts USING(seq) LEFT JOIN event_reasons USING(seq) ORDER BY seq"):
        runs.setdefault(run, dict(task=task, work=work, run=run, events=[]))
        event = dict(kind=kind, tool=tool, at=at)
        if reason:
            event["reason"] = reason
        if counts:
            event["usage"] = json.loads(counts)
        if model:
            event["selected_model"] = model
        runs[run]["events"].append(event)
    reports = dict(db.execute(
        "SELECT a.task, a.report FROM assessments a JOIN events e ON e.task=a.task "
        "GROUP BY a.task HAVING MAX(e.seq)=a.through_seq"))
    task_titles = dict(db.execute("SELECT task, title FROM task_titles"))
    work_titles = {(t, w): title for t, w, title in db.execute("SELECT task, work, title FROM work_titles")}
    for r in runs.values():
        if r["task"] in task_titles:
            r["taskTitle"] = task_titles[r["task"]]
        if (r["task"], r["work"]) in work_titles:
            r["workTitle"] = work_titles[(r["task"], r["work"])]
        if r["task"] in reports:
            r["assessment"] = json.loads(reports.pop(r["task"]))
    return list(runs.values())


def evaluate(db, task, report):
    with db:
        db.execute("BEGIN IMMEDIATE")
        runs = [r for r in history(db) if r["task"] == task]
        result = assess(runs, report)
        db.execute("INSERT OR REPLACE INTO assessments "
                   "SELECT ?,MAX(seq),? FROM events WHERE task=?", (task, json.dumps(result), task))
    return result


def page(runs, live=False, db=None):
    """Embed escaped data last, outside the Vue template."""
    payload = json.dumps({"live": live, "runs": runs, "rankings": rankings(runs), "strategy": strategy(db, runs)}, ensure_ascii=False).replace("<", "\\u003c")
    template = (UI / "canvas.html").read_text(encoding="utf-8")
    icon = "data:image/svg+xml;base64," + base64.b64encode((UI / "favicon.svg").read_bytes()).decode("ascii")
    vendor = UI / "vendor"
    vue = (vendor / "vue-3.5.46.js").read_text(encoding="utf-8")
    license_text = (vendor / "LICENSE").read_text(encoding="utf-8")
    return (template.replace("__ICON__", icon)
            .replace("/* VUE */", f"/*{license_text}*/\n{vue}")
            .replace("/* APP */", (UI / "canvas.js").read_text(encoding="utf-8"))
            .replace("/* CSS */", (UI / "canvas.css").read_text(encoding="utf-8"))
            .replace("__DATA__", payload))


class Handler(BaseHTTPRequestHandler):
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
                    body = json.dumps(dict(runs=runs, rankings=rankings(runs), strategy=strategy(db, runs))).encode()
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run")
    run.add_argument("--save-prompt", action="store_true", help="在本机记录本轮标准输入中的委派提示词")
    run.add_argument("task", type=alias)
    run.add_argument("work", type=alias)
    run.add_argument("delegate", type=Path)
    run.add_argument("args", nargs=argparse.REMAINDER)
    check = sub.add_parser("review")
    check.add_argument("run")
    check.add_argument("decision", choices=["accepted", "rejected"])
    check.add_argument("--reason", type=short_reason)
    note = sub.add_parser("explain")
    note.add_argument("run")
    note.add_argument("reason", type=short_reason)
    grade = sub.add_parser("assess")
    grade.add_argument("task", type=alias)
    label = sub.add_parser("title")
    label.add_argument("task", type=alias)
    label.add_argument("task_title")
    label.add_argument("work", nargs="?", type=alias)
    label.add_argument("work_title", nargs="?")
    sub.add_parser("recommend")
    sub.add_parser("diagnose")
    sub.add_parser("snapshot")
    sub.add_parser("serve").add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.action == "run":
        command = [sys.executable, str(args.delegate), *args.args]
        if args.save_prompt:
            with tempfile.TemporaryFile() as source:
                source.write(sys.stdin.buffer.read())
                source.seek(0)
                return capture(args.db, args.task, args.work, command, source)
        return capture(args.db, args.task, args.work, command)
    db = connect(args.db)
    try:
        if args.action in ("review", "explain"):
            try:
                if args.action == "explain":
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
            print(result["score"])
        elif args.action == "title":
            try:
                set_title(db, args.task, args.task_title, args.work, args.work_title)
            except ValueError as exc:
                parser.error(str(exc))
        elif args.action == "recommend":
            print(json.dumps(rankings(history(db)), ensure_ascii=False, indent=2))
        elif args.action == "snapshot":
            print(page(history(db), db=db))
        elif args.action == "diagnose":
            try:
                save_review(db, history(db), json.load(sys.stdin))
            except ValueError as exc:
                parser.error(str(exc))
    finally:
        db.close()
    if args.action == "serve":
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.path = args.db
            print(f"http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
