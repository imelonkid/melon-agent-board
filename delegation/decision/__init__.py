"""Lead-declared decisions and handoffs. Only summaries belong here, never prompts."""
import json
import re
import sys
from delegation import sessions


SCHEMA = """
CREATE TABLE IF NOT EXISTS task_decisions (
  task TEXT NOT NULL, revision INTEGER NOT NULL, mode TEXT NOT NULL, plan TEXT NOT NULL,
  at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), PRIMARY KEY(task,revision)
);
CREATE TABLE IF NOT EXISTS task_run_links (
  run TEXT PRIMARY KEY, task TEXT NOT NULL, work TEXT NOT NULL, revision INTEGER NOT NULL,
  author TEXT
);
CREATE TABLE IF NOT EXISTS task_handoffs (
  id INTEGER PRIMARY KEY, task TEXT NOT NULL, work TEXT NOT NULL, revision INTEGER NOT NULL,
  run TEXT UNIQUE, report TEXT NOT NULL, at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS task_closures (
  task TEXT NOT NULL, revision INTEGER NOT NULL, report TEXT NOT NULL,
  at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), PRIMARY KEY(task,revision)
);
"""
PENDING = ("start", "init", "step", "submitted")


def _fields(data, required, optional=()):
    if not isinstance(data, dict) or not set(required) <= data.keys() <= set(required).union(optional):
        raise ValueError("请核对字段，必填 " + ", ".join(required) + "，可选 " + ", ".join(optional))


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 500 or not value.isprintable():
        raise ValueError("请提供 1–500 字的单行脱敏摘要")


def _alias(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w-]{1,48}", value):
        raise ValueError("别名限 1–48 个字母、汉字、数字、下划线或短横线")


def _items(values):
    if not isinstance(values, dict):
        raise ValueError("验收项、分工及依赖应为按别名索引的对象")
    for key, value in values.items():
        _alias(key)
        _text(value)


def _execution(value):
    if not isinstance(value, dict) or not value.keys() <= {"engine", "model", "reason"}:
        raise ValueError("execution 须为仅含可选 engine、model、reason 的对象")
    for item in value.values():
        _text(item)


def _validate(plan, *, scored=False):
    _fields(plan, ("base", "goal", "choice", "reason"),
            ("criteria", "works", "constraints", "size", "risk", "policy"))
    mode = plan["choice"]
    if mode not in ("direct", "delegate", "hybrid", "blocked"):
        raise ValueError("决策限 direct、delegate、hybrid、blocked")
    for key in plan.keys() - {"base", "choice", "criteria", "works"}:
        _text(plan[key])
    criteria = plan.setdefault("criteria", {})
    _items(criteria)
    works = plan.setdefault("works", {})
    if not isinstance(works, dict) or bool(works) != (scored or mode in ("delegate", "hybrid")):
        raise ValueError("仅委派或混合决策应指定非空 works")
    for work, item in works.items():
        _alias(work)
        _fields(item, ("owner", "criteria"), ("deps", "role", "model", "scope"))
        for key in item.keys() - {"criteria", "deps"}:
            _text(item[key])
        _items(item.get("deps", {}))
        ids = item["criteria"]
        if not isinstance(ids, list) or not ids or not all(isinstance(k, str) and k in criteria for k in ids):
            raise ValueError("每项分工须关联有效的验收项")


def _context(plan, work):
    item = plan["works"].get(work)
    if item is None:
        return None
    if "assessment" in plan:
        snapshot = plan["assessment"]
        item = dict(item, binding=snapshot["resolved"][work], scores=snapshot["works"][work]["scores"],
                    independent_of=snapshot["works"][work]["independent_of"])
    return {**item, "goal": plan["goal"], "constraints": plan.get("constraints"),
            "risk": plan.get("risk"), "policy": plan.get("policy"),
            "criteria": {key: plan["criteria"][key] for key in item["criteria"]}}


def _current(db, task):
    return db.execute("""SELECT revision,mode FROM task_decisions
                         WHERE task=? ORDER BY revision DESC LIMIT 1""", (task,)).fetchone()


def _closed(db, task):
    return db.execute("SELECT 1 FROM task_closures WHERE task=?", (task,)).fetchone() is not None


def _plans(db, task):
    return {rev: dict(json.loads(raw), at=at, version=rev) for rev, raw, at in db.execute(
        "SELECT revision,plan,at FROM task_decisions WHERE task=? ORDER BY revision", (task,))}


def _stale(plans, version, work):
    # Compare intermediate revisions too: reverting a change doesn't revalidate old evidence.
    original = _context(plans[version], work)
    return any(_context(plan, work) != original for rev, plan in plans.items() if rev > version)


def bound_stage(db, task, work):
    """Stage hint only. The start transaction checks the actual binding again."""
    row = db.execute("SELECT plan FROM task_decisions WHERE task=? ORDER BY revision DESC LIMIT 1",
                     (task,)).fetchone()
    if row:
        snapshot = json.loads(row[0]).get("assessment")
        if snapshot and work in snapshot["resolved"]:
            binding = snapshot["resolved"][work]
            if binding["lead"]:
                raise ValueError("宿主职责无需启动外部执行端")
            return binding["stage"]


def record_run(db, task, work, run, *, author=None, require_plan=False):
    """Called in the same transaction as the start event, before spawning."""
    current = _current(db, task)
    if current is None:
        if require_plan:
            raise ValueError("请先使用 task plan 登记决策、分工和验收项，再执行 run")
        return  # Legacy task. Never infer a past decision from a later plan.
    version, mode = current
    if _closed(db, task) or mode not in ("delegate", "hybrid"):
        raise ValueError("任务已结项或当前决策禁止委派")
    plans = _plans(db, task)
    if author is not None:
        link = db.execute("SELECT work,revision FROM task_run_links WHERE task=? AND run=?",
                          (task, author)).fetchone()
        if not link or work != link[0] + "-cr" or _stale(plans, link[1], link[0]):
            raise ValueError("审核未关联有效的原始分工")
    elif work not in plans[version]["works"]:
        raise ValueError("分工未列入当前计划")
    db.execute("INSERT INTO task_run_links VALUES(?,?,?,?,?)", (run, task, work, version, author))
    if author is None:
        return _context(plans[version], work)


def summary(db):
    rows = db.execute("""SELECT d.task,d.mode,c.task IS NOT NULL,d.revision FROM task_decisions d
        JOIN (SELECT task,MAX(revision) revision FROM task_decisions GROUP BY task)
        USING(task,revision) LEFT JOIN task_closures c USING(task,revision) ORDER BY d.task""")
    return [dict(task=t, mode=m, closed=bool(c), revision=v) for t, m, c, v in rows]


def view(db, task):
    plans = _plans(db, task)
    if not plans:
        raise ValueError("任务尚未登记决策")
    version = max(plans)
    plan = plans[version]
    runs = [dict(run=r, work=w, version=v, author=a, status=k) for r, w, v, a, k in db.execute("""
        SELECT l.run,l.work,l.revision,l.author,
          (SELECT kind FROM events e WHERE e.run=l.run ORDER BY seq DESC LIMIT 1)
        FROM task_run_links l WHERE task=? AND revision<=? ORDER BY l.rowid""", (task, version))]
    latest = {r["work"]: r["run"] for r in runs if not r["author"]}
    by_id = {r["run"]: r for r in runs}
    for row in runs:
        source = by_id[row["author"]] if row["author"] else row
        row["stale"] = _stale(plans, source["version"], source["work"])
    handoffs = []
    for work, v, raw, at in db.execute("""SELECT work,revision,report,at FROM task_handoffs
            WHERE task=? AND revision<=? ORDER BY id""", (task, version)):
        report = json.loads(raw)
        superseded = work in latest and report.get("run", report.get("through")) != latest[work]
        if report["source"] == "historical":
            report["status"] = db.execute(
                "SELECT kind FROM events WHERE run=? ORDER BY seq DESC LIMIT 1", (report["run"],)
            ).fetchone()[0]
        elif report["source"] == "board":
            report["status"] = by_id[report["run"]]["status"]
        handoffs.append(dict(report, work=work, at=at, stale=superseded or _stale(plans, v, work)))
    row = db.execute("SELECT report,at FROM task_closures WHERE task=? AND revision=?",
                     (task, version)).fetchone()
    covered = {h["work"] for h in handoffs if not h["stale"] and
               (h["source"] in ("native", "lead") or h["status"] == "accepted")}
    missing = [work for work in plan["works"] if work not in covered]
    return dict(missing=missing, task=task, mode=plan["choice"], revision=version, closed=bool(row), plan=plan,
                decisions=list(plans.values()), runs=runs, handoffs=handoffs,
                closure=dict(json.loads(row[0]), at=row[1]) if row else None)


def _check_dependencies(doc, work):
    plan = doc["plan"]
    if "assessment" not in plan or work not in plan["works"]:
        return
    deps = list(plan["works"][work].get("deps", ()))
    if not deps:
        return
    by_id = {r["run"]: r for r in doc["runs"]}
    pending = {
        by_id[r["author"]]["work"] if r["author"] else r["work"]
        for r in doc["runs"]
        if not r["stale"] and r["status"] in PENDING
    }
    unfinished = [dep for dep in deps if dep in pending]
    if unfinished:
        raise ValueError("前置分工仍有未决运行：" + ", ".join(unfinished))
    missing = [dep for dep in deps if dep in doc["missing"] or dep not in plan["works"]]
    if missing:
        raise ValueError("前置分工尚未完成有效交接：" + ", ".join(missing))


def check_dependencies(db, task, work):
    """Called in the start transaction after routing checks for scored plans."""
    _check_dependencies(view(db, task), work)


def _handoff(db, task, work, report):
    _fields(report, ("version", "summary", "evidence"),
            ("run", "source", "artifact", "next", "risk", "execution"))
    for key in report.keys() - {"version", "execution"}:
        _text(report[key])
    version = report["version"]
    doc = view(db, task)
    plans = {plan["version"]: plan for plan in doc["decisions"]}
    if version not in plans or work not in plans[version]["works"]:
        raise ValueError("分工与输入版本不匹配")
    scored = "assessment" in doc["plan"] or "assessment" in plans[version]
    if scored and version != doc["revision"]:
        raise ValueError("评分计划仅可交接当前版本")
    run = report.get("run")
    source = report.setdefault("source", "board" if run else "lead")
    if "assessment" in plans[version]:
        target = plans[version]["assessment"]["resolved"][work]
        if source != target.get("source", "lead" if target["lead"] else "board"):
            raise ValueError("交接来源与评分计划不符，接管须重新绑定")
    if "execution" in report:
        if source != "native":
            raise ValueError("仅 source=native 交接允许填写 execution")
        _execution(report["execution"])
    if scored:
        _check_dependencies(doc, work)
    if source in ("board", "historical"):
        row = db.execute("""SELECT l.revision FROM events e LEFT JOIN task_run_links l ON e.run=l.run
            WHERE e.task=? AND e.work=? AND e.run=? AND e.kind='start'""", (task, work, run)).fetchone()
        if not row or row[0] != (version if source == "board" else None):
            raise ValueError("轮次与任务、分工、决策版本或来源不符")
        if db.execute("SELECT 1 FROM task_handoffs WHERE run=?", (run,)).fetchone():
            raise ValueError("该轮次已交接")
    elif source not in ("native", "lead") or run:
        raise ValueError("仅看板或历史记录能引用运行 ID")
    else:
        # Manual takeover references the last observed run without claiming to be that run.
        latest = db.execute("""SELECT run FROM task_run_links WHERE task=? AND work=? AND author IS NULL
                              ORDER BY rowid DESC LIMIT 1""", (task, work)).fetchone()
        if latest:
            report["through"] = latest[0]
    db.execute("INSERT INTO task_handoffs(task,work,revision,run,report) VALUES(?,?,?,?,?)",
               (task, work, version, run, json.dumps(report)))


def update(db, task, action, data, work=None, *, assessment=None, manual_reason=None):
    """Serialize decision changes, dispatch bindings, handoffs and lead closure."""
    _alias(task)
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = _current(db, task)
        revision = current[0] if current else 0
        if _closed(db, task):
            raise ValueError("任务已结项")
        if action == "plan":
            prior = _plans(db, task).values()
            if assessment is None and any("assessment" in plan for plan in prior):
                raise ValueError("已有评分计划，不能再用手工 plan 替代，请使用 task decide --apply")
            _validate(data, scored=assessment is not None)
            if assessment is not None:
                data = dict(data, assessment=assessment)
            elif manual_reason is not None and data["works"] and not any(p["works"] for p in prior):
                if not manual_reason:
                    raise ValueError("请用 task decide --apply 登记，手工委派需 --manual-reason")
                _text(manual_reason)
                data = dict(data, reason=f"手工计划（{manual_reason}） · {data['reason']}")
                _text(data["reason"])
            if type(data["base"]) is not int or data["base"] != revision:
                raise ValueError("计划已变更，请核对 base")
            db.execute("INSERT INTO task_decisions(task,revision,mode,plan) VALUES(?,?,?,?)",
                       (task, revision + 1, data["choice"], json.dumps(data)))
            return
        if not current or not isinstance(data, dict) or type(data.get("version")) is not int:
            raise ValueError("请指定已登记的决策版本")
        if action == "handoff":
            _handoff(db, task, work, data)
        elif action == "close":
            _fields(data, ("version", "summary", "evidence"))
            _text(data["summary"])
            _text(data["evidence"])
            if data["version"] != revision or current[1] == "blocked":
                raise ValueError("受阻或非当前版本不可结项")
            doc = view(db, task)
            current_runs = [r for r in doc["runs"] if not r["stale"]]
            if any(r["status"] in PENDING for r in current_runs):
                raise ValueError("仍有运行未结束或等待验收")
            if doc["missing"]:
                raise ValueError("仍有分工缺少有效交接或独立验收")
            sessions.release(db, task)
            db.execute("INSERT INTO task_closures(task,revision,report) VALUES(?,?,?)",
                       (task, revision, json.dumps(data)))
        else:
            raise ValueError("未知任务操作")


def add_parser(sub):
    cmd = sub.add_parser("task", help="登记决策、查看任务、交接分工及主控结项")
    commands = cmd.add_subparsers(dest="task_action", required=True)
    preview = commands.add_parser("decide", help="读取评分和依据，预览工作流与模型绑定")
    preview.add_argument("task")
    preview.add_argument("--policy", help="指定评分与角色配置 JSON 文件")
    preview.add_argument("--allow", action="append", help="本次允许的外部执行端，可重复")
    preview.add_argument("--apply", action="store_true", help="登记为新计划，不启动执行端")
    for name, help_text in (("plan", "从标准输入读取完整决策 JSON，首次 base 为 0"),
                            ("show", "查看任务文档与历史"),
                            ("input", "生成仅含本分工的输入摘要"),
                            ("handoff", "从标准输入读取交接 JSON"),
                            ("close", "从标准输入读取主控结项声明 JSON")):
        action = commands.add_parser(name, help=help_text)
        action.add_argument("task")
        if name == "plan":
            action.add_argument("--manual-reason", default="", help="新建手工委派时需明确说明未使用评分的原因")
        if name in ("input", "handoff"):
            action.add_argument("work")


def execute(db, args, *, model_path=None):
    action, task = args.task_action, args.task
    if action == "decide":
        import routing
        from . import planning
        _alias(task)
        policy = planning.load_policy(args.policy or planning.DEFAULT_POLICY)
        routes = routing.routes(model_path)
        allowed = args.allow
        if args.apply or allowed is not None:
            allowed = sorted(set(allowed or []))
        snapshot = planning.prepare(json.load(sys.stdin), policy, routes, allowed)
        if not args.apply:
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
            return
        update(db, task, "plan", planning.to_plan(snapshot), assessment=snapshot)
    elif action not in ("show", "input"):
        data = json.load(sys.stdin)
        update(db, task, action, data, getattr(args, "work", None),
               manual_reason=getattr(args, "manual_reason", None))
    result = view(db, task)
    if action == "input":
        context = _context(result["plan"], args.work)
        if not context or result["closed"]:
            raise ValueError("没有可交接的当前分工")
        result = dict(task=task, version=result["revision"], work=args.work, **context)
    print(json.dumps(result, ensure_ascii=False, indent=2))
