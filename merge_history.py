"""Combine explicitly selected local Board histories into a new database."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile

import board


EXTRA = """
CREATE TABLE IF NOT EXISTS optimization_reports (
  id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
  snapshot TEXT NOT NULL, tasks TEXT NOT NULL, result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS archived_controls (run TEXT PRIMARY KEY, extra INTEGER, stop INTEGER);
CREATE TABLE IF NOT EXISTS history_origins (
  source TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY(source,task)
);
"""


def tables(db):
    return {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def check(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite 完整性检查失败")


def counts(db):
    tasks, runs, events = db.execute("""SELECT
        (SELECT COUNT(*) FROM (SELECT task FROM events UNION SELECT task FROM task_decisions)),
        COUNT(DISTINCT run), COUNT(*) FROM events""").fetchone()
    result = dict(tasks=tasks, runs=runs, events=events)
    for table in ("assessments", "task_decisions", "task_handoffs", "task_closures",
                  "takeovers", "code_reviews", "archived_controls"):
        result[table] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    result["annotations"] = db.execute("SELECT COUNT(*) FROM event_diagnostics WHERE origin='lead'").fetchone()[0]
    return result


def event_streams(db):
    # Local seq values differ across databases. Compare ordered content within each task.
    streams = defaultdict(list)
    for seq, task, *event in db.execute("SELECT * FROM events ORDER BY seq"):
        streams[task].append((seq, event))
    if "task_decisions" in tables(db):
        for task, in db.execute("SELECT DISTINCT task FROM task_decisions"):
            streams.setdefault(task, [])
    return streams


def copy_events(src, dest):
    incoming, existing = event_streams(src), event_streams(dest)
    seq_map = {}
    for task in incoming.keys() & existing.keys():
        if [e for _, e in incoming[task]] != [e for _, e in existing[task]]:
            raise ValueError(f"events 任务历史冲突 {task}")
        for (old, _), (current, _) in zip(incoming[task], existing[task]):
            seq_map[old] = current
    duplicates = len(seq_map)
    # Preserve interleaving, including identical progress events within the same run.
    for seq, task, *event in src.execute("SELECT * FROM events ORDER BY seq"):
        if seq not in seq_map:
            seq_map[seq] = dest.execute("""INSERT INTO events(task,work,run,kind,tool,at)
                                        VALUES(?,?,?,?,?,?)""", (task, *event)).lastrowid
    return seq_map, incoming.keys(), len(seq_map) - duplicates


def copy_table(src, dest, table, seq_map):
    target = "archived_controls" if table == "run_controls" else table
    schema = list(dest.execute(f'PRAGMA table_info("{target}")'))
    cols = [c[1] for c in schema]
    keys = [i for i, c in enumerate(schema) if c[5]]
    # Local integer IDs on handoffs and history snapshots are not identities.
    renumber = cols[0] == "id"
    if renumber:
        seen = Counter(row[1:] for row in dest.execute(f"SELECT * FROM {target}"))
    else:
        where = " AND ".join(f"{cols[i]}=?" for i in keys)
    added = 0
    for row in src.execute(f"SELECT * FROM {table} ORDER BY rowid"):
        values = list(row)
        if table == "run_sessions":
            # History import must not grant access to local executor sessions.
            values[cols.index("provider_id")] = values[cols.index("slot")] = None
        for field in ("seq", "through_seq"):
            if field in cols:
                i = cols.index(field)
                if values[i] not in seq_map:
                    raise ValueError(f"{table} 引用不存在的事件 {values[i]}")
                values[i] = seq_map[values[i]]
        if renumber:
            if seen[row[1:]]:
                seen[row[1:]] -= 1
                continue
            values[0] = None
        else:
            key = tuple(values[i] for i in keys)
            existing = dest.execute(f"SELECT * FROM {target} WHERE {where}", key).fetchone()
            if existing:
                if existing != tuple(values):
                    raise ValueError(f"{table} 主键冲突 {key}")
                continue
        dest.execute(f"INSERT INTO {target} VALUES({','.join('?' for _ in values)})", values)
        added += 1
    return added


def import_copy(src, dest, label):
    check(src)
    names = tables(src)
    unexpected = names - tables(dest)
    if unexpected or "events" not in names:
        raise ValueError(f"无法识别的 Board 数据库或表 {sorted(unexpected)}")
    for name in names - {"analysis_state"}:
        query = f'PRAGMA table_info("{name}")'
        if [c[1] for c in src.execute(query)] != [c[1] for c in dest.execute(query)]:
            raise ValueError(f"表结构不兼容 {name}")
    seq_map, tasks, new_events = copy_events(src, dest)
    added = {}
    for name in sorted(names - {"events", "analysis_state"}):
        n = copy_table(src, dest, name, seq_map)
        if n:
            added[name] = n
    dest.executemany("INSERT OR IGNORE INTO history_origins VALUES(?,?)",
                     ((label, task) for task in tasks))
    return dict(source=label, tasks=len(tasks), events=len(seq_map), new_events=new_events, added=added)


def validate(db):
    # Legacy databases lack foreign keys. Do not publish cross-task or orphan references.
    checks = {
        "events": """SELECT run FROM events GROUP BY run HAVING COUNT(DISTINCT task)>1
                     OR COUNT(DISTINCT work)>1 OR SUM(kind='start')!=1""",
        "assessments": """SELECT task FROM assessments a WHERE NOT EXISTS
                          (SELECT 1 FROM events WHERE task=a.task AND seq=a.through_seq)""",
        "code_reviews": """SELECT author FROM code_reviews c WHERE NOT EXISTS
                         (SELECT 1 FROM events a WHERE a.run=c.author AND (c.reviewer IS NULL OR EXISTS
                         (SELECT 1 FROM events r WHERE r.run=c.reviewer AND r.task=a.task)))""",
        "run_sessions": """SELECT run FROM run_sessions s WHERE NOT EXISTS (
                          SELECT 1 FROM task_run_links a WHERE a.run=s.run AND (s.parent IS NULL OR EXISTS
                          (SELECT 1 FROM task_run_links b WHERE b.run=s.parent AND b.task=a.task AND b.work=a.work)))""",
        "task_run_links": """SELECT run FROM task_run_links l WHERE NOT EXISTS
                            (SELECT 1 FROM events WHERE run=l.run AND task=l.task AND work=l.work)
                            OR (author IS NOT NULL AND NOT EXISTS
                            (SELECT 1 FROM task_run_links a WHERE a.run=l.author AND a.task=l.task))""",
        "task_handoffs": """SELECT run FROM task_handoffs h WHERE run IS NOT NULL AND NOT EXISTS
                           (SELECT 1 FROM events WHERE task=h.task AND work=h.work AND run=h.run)""",
    }
    for name in ("task_handoffs", "task_run_links", "task_closures"):
        checks[name + ".revision"] = f"""SELECT task FROM {name} h WHERE NOT EXISTS
            (SELECT 1 FROM task_decisions WHERE task=h.task AND revision=h.revision)"""
    for name in {"takeovers", "run_routes", "run_engines", "run_prompts", "archived_controls",
                 "run_resolutions"} & tables(db):
        checks[name] = f"SELECT run FROM {name} WHERE run NOT IN (SELECT run FROM events)"
    for name, sql in checks.items():
        bad = db.execute(sql).fetchone()
        if bad:
            raise ValueError(f"{name} 关联冲突 {bad[0]}")
    for task, run, revision, raw, linked in db.execute("""
            SELECT h.task,h.run,h.revision,h.report,l.revision FROM task_handoffs h
            LEFT JOIN task_run_links l USING(run)"""):
        report = json.loads(raw)
        if (report.get("run") != run or report["version"] != revision or
                (report["source"] == "board" and linked != revision) or
                (report["source"] == "historical" and linked is not None)):
            raise ValueError(f"task_handoffs 交接版本冲突 {task}")
    for doc in board.decision.summary(db):
        board.decision.view(db, doc["task"])
    board.worker.refresh(db, board.history)
    check(db)


def publish(db, output):
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A same-directory hard link publishes the complete, mode-0600 backup without overwrite.
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        path = Path(staging) / "events.db"
        path.touch(mode=0o600)
        with closing(sqlite3.connect(path)) as copy:
            db.backup(copy)
            check(copy)
        os.link(path, output)


def merge(sources, output=None):
    if output and output.exists():
        raise ValueError("目标已存在，请指定新文件")
    with closing(sqlite3.connect(":memory:")) as dest:
        dest.executescript(board.SCHEMA + board.POLICY_SCHEMA + board.worker.SCHEMA + EXTRA)
        summary = []
        labels = {}
        for label, path in sources:
            path = path.resolve()
            if labels.setdefault(label, path) != path:
                raise ValueError(f"来源简称重复 {label}")
            with closing(sqlite3.connect(":memory:")) as src:
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as live:
                    live.backup(src)
                with dest:
                    detail = import_copy(src, dest, label)
                detail["policy"] = "default" if path == board.DEFAULT.resolve() else "isolated"
                summary.append(detail)
        validate(dest)
        if output:
            publish(dest, output)
        return dict(written=bool(output), sources=summary, total=counts(dest))


def source(value):
    label, separator, path = value.partition("=")
    if not separator or not path:
        raise argparse.ArgumentTypeError("来源格式为 简称=路径")
    return board.alias(label), Path(path).expanduser()


def main():
    parser = argparse.ArgumentParser(description="只读合并本机历史，默认在内存预演")
    parser.add_argument("--source", required=True, action="append", type=source, help="简称=路径，可重复")
    parser.add_argument("--output", type=Path, help="写出独立的新数据库，拒绝覆盖")
    args = parser.parse_args()
    try:
        result = merge(args.source, args.output)
    except (OSError, sqlite3.Error, ValueError) as err:
        parser.error(str(err))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
