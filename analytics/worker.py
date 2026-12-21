"""Coalesce updates into the latest SQLite snapshot. Only local, repeatable work here."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess
import sys

from delegation import decision
from delegation.core import MAX_EXTENDED_SECONDS
from delegation.policy import PATCH_MODELS, STAGE_MODELS
from scoring import MIN_TASKS, delivered, rankings

REPORT_VERSION = 4
KNOWN_STAGES = STAGE_MODELS.keys() | PATCH_MODELS.keys()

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
                     "run_engines", "run_resolutions", "run_routes", "event_diagnostics", "event_timeouts", "model_choices",
                     "code_reviews", "task_run_links")
    for action in ("INSERT", "UPDATE", "DELETE"))


def _timeout_groups(runs):
    """Count independent tasks at one observed configuration, including successful runs."""
    groups = defaultdict(lambda: defaultdict(set))
    for run in runs:
        events = run["events"]
        if events[-1]["kind"] not in ("submitted", "accepted", "rejected", "failed"):
            continue
        policy = next((e["timeout"] for e in reversed(events) if e.get("timeout")), None)
        if not policy or policy.get("extra_seconds") or policy.get("reason") == "stopped":
            continue
        idle, limit = policy["idle_seconds"], policy["max_seconds"]
        fixed = policy["mode"] == "fixed" if "mode" in policy else idle == limit
        key = (run.get("engine", "Antigravity"), run.get("route", {}).get("stage"),
               policy.get("profile"), policy.get("version"), fixed, idle, limit, policy.get("grace_seconds", 0))
        sample = groups[key][run["task"]]
        if policy.get("reason") in ("idle", "limit"):
            sample.add(policy["reason"])

    observations = []
    for (agent, stage, profile, version, fixed, idle, limit, grace), samples in groups.items():
        tasks = sorted(task for task, reasons in samples.items() if reasons)
        n_idle = sum("idle" in reasons for reasons in samples.values())
        n_limit = sum("limit" in reasons for reasons in samples.values())
        suggestion = None
        if (not fixed and profile and version is not None and stage in KNOWN_STAGES and len(samples) >= MIN_TASKS and len(tasks) >= 2
                and len(tasks) * 10 >= len(samples) * 3):
            if n_idle > n_limit:
                field, current, proposal = "idle", idle, min(idle + 120, limit - grace)
            else:
                field, current, proposal = "limit", limit, min(limit + 300, MAX_EXTENDED_SECONDS)
            if proposal > current:
                suggestion = {"field": field, "from": current, "to": proposal}
        observations.append(dict(agent=agent, stage=stage, profile=profile, version=version, fixed=fixed,
                                 idleSeconds=idle, limitSeconds=limit, graceSeconds=grace, samples=len(samples), tasks=tasks,
                                 timeouts=len(tasks), idle=n_idle, limit=n_limit, suggestion=suggestion))
    # Multiple settings for one version usually mean explicit CLI overrides.
    # Avoid pairing arbitrary settings across adjacent versions.
    series = defaultdict(list)
    for row in observations:
        if not row["fixed"] and row["profile"] and row["version"] is not None and row["stage"] in KNOWN_STAGES:
            series[row["agent"], row["stage"], row["profile"], row["version"]].append(row)
    for (agent, stage, profile, version), current in series.items():
        previous = series.get((agent, stage, profile, version-1))
        if len(current) == 1 and previous and len(previous) == 1:
            before, after = previous[0], current[0]
            delta = None
            if min(before["samples"], after["samples"]) >= MIN_TASKS:
                delta = round(100 * (after["timeouts"]/after["samples"] -
                                     before["timeouts"]/before["samples"]), 1)
            after["impact"] = dict(previous=before["version"], samples=before["samples"],
                                   timeouts=before["timeouts"], delta=delta)
    return observations


def metrics(runs, tasks):
    choices = Counter(t["mode"] for t in tasks)
    engines = defaultdict(Counter)
    failures = defaultdict(Counter)
    for run in runs:
        agent = run.get("engine", "Antigravity")
        count = engines[agent]
        count["rounds"] += 1
        end = run["events"][-1]["kind"]
        if end in ("accepted", "rejected", "failed", "unknown", "submitted"):
            count[end] += 1
        count["delivered"] += int(delivered(run))
        fault = run["events"][-1].get("failure")
        if fault or end in ("failed", "unknown"):
            failures[agent][fault["code"] if fault else end] += 1
        count["takeovers"] += int("takeover" in run)
        count["timeouts"] += int(any(e.get("timeout", {}).get("reason") in ("idle", "limit")
                                      for e in run["events"]))
    groups = defaultdict(list)
    grades = rankings(runs)
    for grade in grades:
        if (grade["eligible"] and grade["stage"] in KNOWN_STAGES
                and grade["capability"] and grade["route"]):
            groups[grade["category"], grade["stage"], grade["role"], grade["capability"]].append(grade)
    suggestions = []
    for (category, stage, _, _), peers in groups.items():
        if (len(peers) >= 2 and peers[0]["score"] > peers[1]["score"]
                and peers[0]["route"] != peers[1]["route"]):
            suggestions.append(dict(category=category, stage=stage, candidate=peers[0], comparison=peers[1]))
    return dict(choices=choices, closed=sum(t["closed"] for t in tasks),
                engines={a: dict(c, failures=failures[a]) for a, c in engines.items()},
                models=grades, suggestions=suggestions, timeoutGroups=_timeout_groups(runs))


def refresh(db, history):
    # Keep the read transaction short. A slower worker cannot publish over newer inputs.
    with db:
        db.execute("BEGIN")
        state = latest(db)
        if not state["stale"]:
            return
        revision = state["revision"]
        runs = history(db)
        tasks = decision.summary(db)
    report = dict(metrics(runs, tasks), algorithmVersion=REPORT_VERSION)
    with db:
        db.execute("""UPDATE analysis_state SET completed=?, updated=CURRENT_TIMESTAMP, report=?
                      WHERE revision=? AND completed IS ?""",
                   (revision, json.dumps(report), revision, state["completed"]))


def latest(db):
    rev, done, updated, data = db.execute(
        "SELECT revision,completed,updated,report FROM analysis_state").fetchone()
    report = json.loads(data) if data else None
    if report and report.get("algorithmVersion") != REPORT_VERSION:
        report = None
    return dict(revision=rev, completed=done, updated=updated, stale=rev != done or report is None,
                report=report)


def schedule(path):
    # The CLI exits immediately. A missed launch leaves the revision visibly stale.
    script = Path(__file__).resolve().parents[1] / "board.py"
    try:
        subprocess.Popen([sys.executable, str(script), "--db", str(path.resolve()), "analyze", "--refresh"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        print(f"后台统计未启动，请使用 analyze --refresh 重算 ({exc})", file=sys.stderr)
