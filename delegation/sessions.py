"""Board-owned session bindings. Never send a transcript or guess the latest CLI session."""
from collections import namedtuple
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS run_sessions (
  run TEXT PRIMARY KEY, parent TEXT, action TEXT NOT NULL, reason TEXT NOT NULL,
  scope TEXT NOT NULL, slot TEXT, provider_id TEXT
);
"""
LABELS = {"new":"新会话", "resume":"续接原会话", "handoff":"基于交接继续", "restart":"重新执行"}
Source = namedtuple("Source", "task work revision status code scope slot provider")
BLOCKED = {"auth", "permission", "model_mismatch", "stopped", "integration", "review_blocked"}


def options(parser):
    parser.add_argument("--keep-session", action="store_true", help="允许执行端在本机保存本次会话")
    parser.add_argument("--recover", metavar="RUN", help="按原轮次恢复，默认只允许原会话续接")
    parser.add_argument("--recovery", choices=("resume","handoff","restart"), help="使用交接材料或重做须显式指定")
    parser.add_argument("--checked", action="store_true", help="主控已核对现场、权限及已有产物")


def request(args, root, legacy):
    if not args.recover and (args.recovery or args.checked):
        raise ValueError("恢复参数需要 --recover RUN")
    if not args.keep_session and not args.recover:
        return None
    if legacy:
        raise ValueError("仅内置执行端支持会话管理")
    def paths(items):
        return sorted(str((args.cwd / name).resolve()) for name in items)

    return dict(files=paths(getattr(args, "edit", [])), read=paths(getattr(args, "read", [])),
                tools=sorted(getattr(args, "tools", [])), parent=args.recover, action=(args.recovery or "resume") if args.recover else "new",
                checked=args.checked, keep=args.keep_session, root=str(root.resolve()),
                cwd=str(args.cwd.resolve()), project=args.project)


def previous(db, run):
    row = db.execute("""SELECT l.task,l.work,l.revision,e.kind,d.code,s.scope,s.slot,s.provider_id
        FROM task_run_links l JOIN events e USING(run)
        LEFT JOIN event_diagnostics d ON d.seq=e.seq LEFT JOIN run_sessions s USING(run)
        WHERE l.run=? AND l.author IS NULL ORDER BY e.seq DESC LIMIT 1""", (run,)).fetchone()
    if not row:
        raise ValueError("找不到可恢复的分工轮次")
    source = Source(*row)
    if source.status not in ("failed", "rejected", "accepted", "unknown"):
        raise ValueError("原轮次未结束或待验收")
    if db.execute("SELECT 1 FROM takeovers WHERE run=?", (run,)).fetchone():
        raise ValueError("已接管的轮次不能恢复")
    return source


def advice(db, run, source=None):
    source = source or previous(db, run)
    task, work = source.task, source.work
    if db.execute("SELECT 1 FROM task_closures WHERE task=?", (task,)).fetchone():
        raise ValueError("任务已结项")
    latest = db.execute("SELECT run FROM task_run_links WHERE task=? AND work=? ORDER BY rowid DESC LIMIT 1",
                        (task, work)).fetchone()
    if latest != (run,):
        raise ValueError("请从该分工最新轮次恢复")
    current = db.execute("SELECT max(revision) FROM task_decisions WHERE task=?", (task,)).fetchone()[0]
    if current != source.revision:
        return "handoff", "计划已更新，按新授权重新交接"
    if source.status == "unknown" or source.code in BLOCKED:
        return "check", "先核对中断原因、权限和已有产物"
    if not source.provider:
        return "handoff", "缺少可续接会话，核对成果后提供交接材料"
    if source.code in ("timeout_idle", "timeout_limit"):
        return "resume", "执行超时，保留已有会话并核对剩余工作"
    return "resume", "同一分工已有会话，按原范围继续"


def bind(db, key, resolved, request):
    """Runs inside the start transaction. A competing recovery must see the new run."""
    task, work, run = key
    parent, action = request["parent"], request["action"]
    keep = request["keep"] or action == "resume"
    stage = resolved["stage"]
    if keep and (stage in (None, "review", "swarm") or resolved["model"] in (None, "auto")):
        raise ValueError("请使用明确的模型和阶段，独立审查和 swarm 不复用会话")
    boundary = [request[k] for k in ("project", "root", "cwd", "files", "read", "tools")]
    boundary.extend([resolved["engine"], resolved["model"], stage])
    scope = hashlib.sha256(json.dumps(boundary, ensure_ascii=False).encode()).hexdigest()
    provider = None
    slot = uuid.uuid4().hex if keep else None
    reason = "主控允许本机保留上下文"
    if parent:
        source = previous(db, parent)
        if (source.task, source.work) != (task, work):
            raise ValueError("不可跨任务或分工恢复")
        recommendation, reason = advice(db, parent, source)
        if not request["checked"] and (action != "resume" or recommendation == "check" or request["files"]):
            raise ValueError("请核对现场和已有成果，并传 --checked")
        if action == "resume":
            if recommendation == "handoff" or source.scope != scope:
                raise ValueError("原会话不可用或授权范围变化，请明确选择交接或重做")
            slot, provider = source.slot, source.provider
            if not provider:
                raise ValueError("原轮次没有可续接的会话")
            if recommendation == "check":
                reason = "主控已核对阻塞原因，继续原会话"
        else:
            reason = "主控已核对成果，" + ("使用新授权材料交接" if action == "handoff" else "明确要求重新执行")
    db.execute("INSERT INTO run_sessions VALUES(?,?,?,?,?,?,NULL)", (run,parent,action,reason,scope,slot))
    if slot:
        request["binding"] = dict(slot=slot, provider=provider)


def observe(db, run, binding, data):
    provider = data.get("thread_id") or data.get("conversation_id")
    if not isinstance(provider, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", provider):
        raise ValueError("未取得有效会话标识")
    if binding["provider"] and binding["provider"] != provider:
        raise ValueError("会话标识不一致")
    db.execute("UPDATE run_sessions SET provider_id=? WHERE run=?", (provider, run))


def release(db, task):
    db.execute("""UPDATE run_sessions SET provider_id=NULL, slot=NULL
               WHERE run IN (SELECT run FROM task_run_links WHERE task=?)""", (task,))


def read_binding():
    value = os.environ.pop("MELON_BOARD_SESSION", None)
    return json.loads(value) if value else None


@contextmanager
def workspace(binding):
    # Recreate the same empty working directory. No project files, even on resume.
    if not binding:
        with tempfile.TemporaryDirectory() as cwd:
            yield cwd
        return
    path = Path(tempfile.gettempdir()) / ("melon-session-" + uuid.UUID(binding["slot"]).hex)
    path.mkdir(mode=0o700)
    try:
        yield path
    finally:
        path.rmdir()
