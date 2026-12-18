"""Read-only local observer for antigravity-delegate. Python 3.10+."""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from scoring import assess, rankings

DEFAULT = Path(__file__).resolve().parent / "data" / "events.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY, task TEXT NOT NULL, work TEXT NOT NULL,
  run TEXT NOT NULL, kind TEXT NOT NULL, tool TEXT NOT NULL,
  at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS model_choices (seq INTEGER PRIMARY KEY, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage_counts (seq INTEGER PRIMARY KEY, counts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assessments (task TEXT PRIMARY KEY, through_seq INTEGER, report TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS run_events ON events(run,seq);
"""
UI = Path(__file__).resolve().parent / "ui"


def connect(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=0.5)
    db.executescript(SCHEMA)
    return db


def append(db, key, kind, tool="", selected_model=None, usage=None):
    with db:
        event = db.execute("INSERT INTO events(task,work,run,kind,tool) VALUES(?,?,?,?,?)",
                   (*key, kind, tool))
        if usage:
            db.execute("INSERT INTO usage_counts VALUES(?,?)", (event.lastrowid, json.dumps(usage)))
        if selected_model:
            db.execute("INSERT INTO model_choices VALUES(?,?)", (event.lastrowid, selected_model))


def capture(path, task, work, command):
    run = uuid.uuid4().hex
    key = task, work, run
    db = None
    outcome = None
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

    def record(kind, tool=""):
        nonlocal db
        if db is not None:
            try:
                append(db, key, kind, tool, selected_model, usage)
            except sqlite3.Error as exc:
                print("采集中断", type(exc).__name__, file=sys.stderr)
                db.close()
                db = None

    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE) as child:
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
    record("failed" if code or outcome is False else "submitted" if outcome else "unknown")
    if db is not None:
        db.close()
    return code


def review(db, run, decision):
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT task,work,kind FROM events WHERE run=? ORDER BY seq DESC LIMIT 1",
                         (run,)).fetchone()
        if not row or row[2] != "submitted":
            raise ValueError("仅待复核轮次可以验收")
        append(db, (row[0], row[1], run), decision)


def history(db):
    runs = {}
    for task, work, run, kind, tool, at, model, counts in db.execute(
            "SELECT task,work,run,kind,tool,at,label,counts FROM events LEFT JOIN model_choices USING(seq) "
            "LEFT JOIN usage_counts USING(seq) ORDER BY seq"):
        runs.setdefault(run, dict(task=task, work=work, run=run, events=[]))
        event = dict(kind=kind, tool=tool, at=at)
        if counts:
            event["usage"] = json.loads(counts)
        if model:
            event["selected_model"] = model
        runs[run]["events"].append(event)
    reports = dict(db.execute(
        "SELECT a.task, a.report FROM assessments a JOIN events e ON e.task=a.task "
        "GROUP BY a.task HAVING MAX(e.seq)=a.through_seq"))
    for r in runs.values():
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


def page(runs, live=False):
    """Embed escaped data last, outside the Vue template."""
    payload = json.dumps({"live": live, "runs": runs, "rankings": rankings(runs)}, ensure_ascii=False).replace("<", "\\u003c")
    template = (UI / "canvas.html").read_text(encoding="utf-8")
    vendor = UI / "vendor"
    vue = (vendor / "vue-3.5.46.js").read_text(encoding="utf-8")
    license_text = (vendor / "LICENSE").read_text(encoding="utf-8")
    return (template.replace("/* VUE */", f"/*{license_text}*/\n{vue}")
            .replace("/* APP */", (UI / "canvas.js").read_text(encoding="utf-8"))
            .replace("/* CSS */", (UI / "canvas.css").read_text(encoding="utf-8"))
            .replace("__DATA__", payload))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if (self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                or self.path not in ("/", "/events")):
            self.send_error(404)
            return
        db = connect(self.server.path)
        try:
            runs = history(db)
        finally:
            db.close()
        if self.path == "/events":
            body, mime = json.dumps({"runs": runs, "rankings": rankings(runs)}).encode(), "application/json"
        else:
            body, mime = page(runs, live=True).encode(), "text/html"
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run")
    run.add_argument("task", type=alias)
    run.add_argument("work", type=alias)
    run.add_argument("delegate", type=Path)
    run.add_argument("args", nargs=argparse.REMAINDER)
    check = sub.add_parser("review")
    check.add_argument("run")
    check.add_argument("decision", choices=["accepted", "rejected"])
    grade = sub.add_parser("assess")
    grade.add_argument("task", type=alias)
    sub.add_parser("recommend")
    sub.add_parser("snapshot")
    sub.add_parser("serve")
    args = parser.parse_args()
    if args.action == "run":
        return capture(args.db, args.task, args.work, [sys.executable, str(args.delegate), *args.args])
    db = connect(args.db)
    try:
        if args.action == "review":
            try:
                review(db, args.run, args.decision)
            except ValueError as exc:
                parser.error(str(exc))
        elif args.action == "assess":
            try:
                result = evaluate(db, args.task, json.load(sys.stdin))
            except ValueError as exc:
                parser.error(str(exc))
            print(result["score"])
        elif args.action == "recommend":
            print(json.dumps(rankings(history(db)), ensure_ascii=False, indent=2))
        elif args.action == "snapshot":
            print(page(history(db)))
    finally:
        db.close()
    if args.action == "serve":
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.path = args.db
            print(f"http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
