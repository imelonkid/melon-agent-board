"""Coalesce updates into the latest SQLite snapshot. Only local, repeatable work here."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess
import sys

from delegation import decision
from scoring import rankings

# All changes to business inputs invalidate the previous report, including a
# reassessment at the same event sequence. Reports never invalidate themselves.
SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis_state (
  id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, completed INTEGER,
  updated TEXT, report TEXT
);
INSERT OR IGNORE INTO analysis_state(id, revision) VALUES(1, 0);
""" + "".join(f"""
CREATE TRIGGER IF NOT EXISTS invalidate_{table}_{action} AFTER {action} ON {table}
BEGIN UPDATE analysis_state SET revision=revision+1 WHERE id=1; END;
""" for table in ("events", "assessments", "task_decisions", "task_closures", "takeovers",
                     "run_engines", "event_timeouts", "model_choices")
    for action in ("INSERT", "UPDATE", "DELETE"))


def metrics(runs, tasks):
    choices = Counter(t["mode"] for t in tasks)
    engines = defaultdict(Counter)
    for run in runs:
        count = engines[run.get("engine", "Antigravity")]
        count["rounds"] += 1
        end = run["events"][-1]["kind"]
        if end in ("accepted", "rejected", "failed", "unknown", "submitted"):
            count[end] += 1
        count["takeovers"] += int("takeover" in run)
        count["timeouts"] += int(any(e.get("timeout", {}).get("reason") in ("idle", "limit")
                                      for e in run["events"]))
    groups = defaultdict(list)
    grades = rankings(runs)
    for grade in grades:
        if grade["eligible"] and grade["stage"]:
            groups[grade["category"],grade["stage"]].append(grade)
    suggestions = []
    for (category, stage), peers in groups.items():
        if len(peers) >= 2 and peers[0]["score"] > peers[1]["score"]:
            suggestions.append(dict(category=category, stage=stage, candidate=peers[0], comparison=peers[1]))
    return dict(choices=choices, closed=sum(t["closed"] for t in tasks),
                engines=engines, models=grades, suggestions=suggestions)


def refresh(db, history):
    # Keep the read transaction short. A slower worker cannot publish over newer inputs.
    with db:
        db.execute("BEGIN")
        revision, completed = db.execute("SELECT revision,completed FROM analysis_state").fetchone()
        if revision == completed:
            return
        runs = history(db)
        tasks = decision.summary(db)
    report = metrics(runs, tasks)
    with db:
        db.execute("""UPDATE analysis_state SET completed=?, updated=CURRENT_TIMESTAMP, report=?
                      WHERE revision=? AND completed IS NOT ?""",
                   (revision, json.dumps(report), revision, revision))


def latest(db):
    rev, done, updated, data = db.execute(
        "SELECT revision,completed,updated,report FROM analysis_state").fetchone()
    return dict(revision=rev, completed=done, updated=updated, stale=rev != done,
                report=json.loads(data) if data else None)


def schedule(path):
    # The CLI exits immediately. A missed launch leaves the revision visibly stale.
    script = Path(__file__).resolve().parents[1] / "board.py"
    try:
        subprocess.Popen([sys.executable, str(script), "--db", str(path.resolve()), "analyze", "--refresh"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        print(f"后台统计未启动，请使用 analyze --refresh 重算 ({exc})", file=sys.stderr)
