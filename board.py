"""Read-only local observer for antigravity-delegate. Python 3.10+."""
import argparse
import html
import json
import re
import sqlite3
import subprocess
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent / "data" / "events.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY, task TEXT NOT NULL, work TEXT NOT NULL,
  run TEXT NOT NULL, kind TEXT NOT NULL, tool TEXT NOT NULL,
  at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS run_events ON events(run,seq);
"""
LABEL = dict(start="启动中", init="执行中", step="执行中", submitted="待复核",
             failed="未完成", unknown="状态未知", accepted="已验收", rejected="验收未通过")


def connect(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=0.5)
    db.executescript(SCHEMA)
    return db


def append(db, key, kind, tool=""):
    with db:
        db.execute("INSERT INTO events(task,work,run,kind,tool) VALUES(?,?,?,?,?)",
                   (*key, kind, tool))


def capture(path, task, work, command):
    run = uuid.uuid4().hex
    key = task, work, run
    db = None
    outcome = None
    initialized = False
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
                append(db, key, kind, tool)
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
    for task, work, run, kind, tool, at in db.execute(
            "SELECT task,work,run,kind,tool,at FROM events ORDER BY seq"):
        runs.setdefault(run, dict(task=task, work=work, run=run, events=[]))
        runs[run]["events"].append(dict(kind=kind, tool=tool, at=at))
    return list(runs.values())


def page(runs):
    groups = {}
    for r in runs:
        groups.setdefault(r["task"], {}).setdefault(r["work"], []).append(r)
    body = []
    for task, items in reversed(groups.items()):
        body.append(f"<h2>{html.escape(task)} <small> / {len(items)} 项工作</small></h2>")
        for name, rounds in items.items():
            r = rounds[-1]
            state = r["events"][-1]["kind"]
            body.append(f'<article><b>{html.escape(name)}</b> <span class="{state}">{LABEL[state]}</span>'
                        f'<p>Codex → Antigravity · R{len(rounds)}</p>')
            for i, item in reversed(list(enumerate(rounds, 1))):
                body.append(f'<h4>R{i} · {html.escape(item["run"])}</h4>')
                for e in item["events"]:
                    text = "步骤更新" if e["kind"] == "step" else LABEL[e["kind"]]
                    body.append(f'<div>{e["at"][11:23]}　{text}　{html.escape(e["tool"])}</div>')
            body.append("</article>")
    content = "".join(body) or "<p>等待首次委派</p>"
    return """<!doctype html><html lang="zh"><meta charset="utf-8">
<title>melon.board · 委派记录</title>
<style>body{margin:5vh auto;width:min(90%,900px);background:#f5f6f8;color:#172339;font:15px system-ui}
article{background:white;border:1px solid #dfe4ec;padding:22px;border-radius:14px;margin:12px 0}
b{font-size:19px}span{float:right;color:#284cd5}small,p,h4{color:#637088}
div{font:13px/2 monospace}.failed,.rejected{color:#c23c40}.accepted{color:#008264}
.submitted,.unknown{color:#a56800}h4{overflow-wrap:anywhere}</style>
<h1>melon<span style="float:none">.</span>board</h1>
<p>仅显示已接入的运行 · 最后记录状态 · UTC</p><small id="sync"></small>
<main>""" + content + """</main></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}" or self.path != "/":
            self.send_error(404)
            return
        db = connect(self.server.path)
        try:
            body = page(history(db))
        finally:
            db.close()
        body = body.replace("</html>", """<script>
async function refresh(){
  const sync=document.querySelector('#sync');
  try{
    const res=await fetch('/',{signal:AbortSignal.timeout(2500)});
    if(!res.ok)throw Error();
    const next=new DOMParser().parseFromString(await res.text(),'text/html').querySelector('main');
    const old=document.querySelector('main');
    if(!old.isEqualNode(next))old.replaceWith(next);
    sync.textContent='本地预览已连接 · 每秒刷新';
  }catch{sync.textContent='连接中断 · 以下为上次快照'}
  setTimeout(refresh,1000)
}
refresh()
</script></html>""").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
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
