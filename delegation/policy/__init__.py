"""Resolve stage defaults, model routes, allowed operations and time limits."""
import json
import os
from pathlib import Path
import sqlite3
import threading
from contextlib import closing

from delegation.core import ControlError
from policy_store import DEFAULT_PROFILES


STAGE_MODELS = {
    "design": "gemini-4-neon-high",
    "architecture": "gemini-4-carbon-high",
    "implement": "gemini-4-neon-medium",
    "complex": "gemini-4-neon-high",
    "rework": "gemini-4-neon-high",
    "escalate": "gemini-4-carbon-high",
    "review": "gemini-4-neon-high",
    "maintenance": "gemini-4-hydrogen-medium",
    "swarm": "gemini-pro-orchestrator-neon",
}
STAGE_MODELS["patch_review"] = STAGE_MODELS["review"]
PATCH_MODELS = {"small": "qwen4-max", "unit": "qwen4-max", "fix": "deepseek-v4-pro"}
SWARM_MODELS = frozenset({"gemini-pro-orchestrator-neon", "gemini-pro-orchestrator"})
READ_ONLY_STAGES = frozenset({"design", "architecture", "escalate", "review", "patch_review"})
EDIT_REQUIRED_STAGES = frozenset({"implement", "complex", "rework", "swarm"})


IDLE_SECONDS = {k: profile["idle"]*60 for k, profile in DEFAULT_PROFILES.items()}


def policy_path():
    return Path(os.environ.get("MELON_BOARD_POLICY", Path.home()/".config/melon-board/timeouts.db"))


def control_reader():
    """Keep Board paths and run IDs private to this dispatcher."""
    db_path = os.environ.pop("MELON_BOARD_DB", None)
    run = os.environ.pop("MELON_BOARD_RUN", None)
    os.environ.pop("MELON_BOARD_POLICY", None)
    if not db_path:
        return None
    uri = Path(db_path).as_uri() + "?mode=ro"

    def read():
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=.3)) as db:
                return db.execute("SELECT extra,stop FROM run_controls WHERE run=?", (run,)).fetchone()
        except sqlite3.Error as exc:
            raise ControlError(f"读取委派控制失败 ({type(exc).__name__})") from exc

    return read


def timeout_policy(profile):
    path = policy_path()
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT version,profiles FROM timeout_versions ORDER BY version DESC LIMIT 1").fetchone()
        if row:
            values = json.loads(row[1])[profile]
            return row[0], values["idle"]*60, values["limit"]*60, values["grace"]*60
    values = DEFAULT_PROFILES[profile]
    return 0, values["idle"]*60, values["limit"]*60, values["grace"]*60


def add_timeout_options(parser):
    parser.add_argument("--timeout", type=int, help="固定总时限（秒），不动态续时")
    parser.add_argument("--timeout-profile", choices=IDLE_SECONDS, help="独立于模型的超时档位")
    parser.add_argument("--idle-timeout", type=int, help="无进展时限（秒）")
    parser.add_argument("--max-timeout", type=int, help="总时限（秒），默认无进展时限的两倍")


def default_profile(stage, editing):
    if stage in ("complex", "rework", "swarm"):
        return "complex"
    return "implement" if editing else "review"


def apply_timeout(args, parser):
    args.grace = 0
    args.version = None
    if args.timeout is not None:
        if args.timeout_profile or args.idle_timeout is not None or args.max_timeout is not None:
            parser.error("--timeout 不可与动态超时选项同时使用")
        args.idle_timeout = args.max_timeout = args.timeout
    else:
        profile = default_profile(args.stage, getattr(args, "edit", None))
        args.timeout_profile = args.timeout_profile or profile
        if args.idle_timeout is None:
            args.version, args.idle_timeout, limit, grace = timeout_policy(args.timeout_profile)
            if args.max_timeout is None:
                args.max_timeout, args.grace = limit, grace
        elif args.max_timeout is None:
            args.max_timeout = 2 * args.idle_timeout
    if not 0 < args.idle_timeout <= args.max_timeout <= threading.TIMEOUT_MAX:
        parser.error("时限须为正整数，且无进展时限不得超过总时限或系统等待上限")


def resolve(args, parser, adapters, *, model_path=None):
    if args.conversation is not None and (not args.conversation.strip() or args.conversation.startswith("-")):
        parser.error("请提供上次记录的会话 ID")
    if args.stage in READ_ONLY_STAGES and args.edit:
        parser.error(f"阶段 {args.stage} 为只读阶段，禁止使用 --edit")
    if args.stage in EDIT_REQUIRED_STAGES and not args.edit:
        parser.error(f"阶段 {args.stage} 必须通过 --edit 显式指定允许编辑的相对路径")
    use_route = args.model is None and not (args.engine or args.conversation) and args.stage and args.stage != "swarm"
    path = model_path or policy_path().with_suffix(".routes.db")
    args.route_version, overrides = 0, {}
    if (model_path or use_route) and path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            row = db.execute("SELECT version,routes FROM model_versions ORDER BY version DESC LIMIT 1").fetchone()
        if row:
            args.route_version, overrides = row[0], json.loads(row[1])
    args.route_reason = ("显式模型" if args.model else "续接原会话" if args.conversation else
                         "显式执行端" if args.engine else "内置默认")
    route = overrides.get(args.stage) if use_route else None
    if route:
        args.route_reason = "阶段配置"
        args.engine, _, args.model = route.partition("/")
        if args.engine not in adapters or not args.model:
            parser.error("已保存的路由不适用于当前执行端")
    if args.model is not None:
        args.model = args.model.strip()
        if not args.model or args.model.startswith("-"):
            parser.error("请提供有效的模型标识")
    if args.stage in PATCH_MODELS:
        args.engine = args.engine or "claude"
        args.model = args.model or PATCH_MODELS[args.stage]
        if args.engine != "claude" or args.model not in PATCH_MODELS.values():
            parser.error("低风险编码只允许 qwen4-max 或 deepseek-v4-pro")
    args.engine = args.engine or "agy"
    if args.engine == "claude":
        if args.edit or args.require_tool or args.require_read or args.conversation or not args.model:
            parser.error("Claude Code 仅处理输入材料，由看板隔离编辑与审核，禁止直接读写文件或续接会话")
    args.requested_model = args.model or (STAGE_MODELS[args.stage] if args.stage else None)
    if args.stage == "swarm" and args.requested_model not in SWARM_MODELS:
        parser.error("阶段 swarm 仅允许模型 gemini-pro-orchestrator-neon 或 gemini-pro-orchestrator")
    for path in args.edit + args.require_read:
        target = (args.cwd / path).resolve()
        if path.is_absolute() or args.cwd not in target.parents:
            parser.error("--edit 和 --require-read 必须指定项目内的相对路径")
    if args.stage == "swarm":
        edit_targets = [(args.cwd / path).resolve() for path in args.edit]
        if len(edit_targets) < 2:
            parser.error("阶段 swarm 至少需要两个不同且不嵌套的 --edit 文件")
        if any(target.is_dir() for target in edit_targets):
            parser.error("阶段 swarm 的 --edit 必须指定文件而非目录")
        for idx, first in enumerate(edit_targets):
            for second in edit_targets[idx + 1:]:
                if first == second or first in second.parents or second in first.parents:
                    parser.error("阶段 swarm 的 --edit 文件必须互不相同且互不嵌套")


def build_prompt(args, task):
    scope = "本次只读。不要修改文件、创建计划文件或改变外部状态。"
    if args.stage in PATCH_MODELS:
        scope = "你是编码者，在给定文件内容上生成代码变更。只返回要求的 JSON，不直接操作文件。"
    if args.edit:
        scope = "只允许编辑以下项目相对路径，保留已有改动：" + json.dumps(
            [str(p) for p in args.edit], ensure_ascii=False)
    if args.stage == "swarm":
        delegation = (
            "本次允许一层原生 swarm 并行派发（使用原生 swarm 工具，action=add），"
            "至少派发两名不同非空 name 的 worker 分别负责不同授权文件；"
            "action=add 成功仅代表已派发待复核；"
            "禁止递归委派，且必须将允许编辑范围与全部安全约束传递给每名 worker。"
        )
    else:
        delegation = "直接执行本次委派，禁止再委派或调用其他代理。"
    return (
        delegation + scope +
        "不要读取凭据或无关数据，不要提交、推送、发布或修改授权配置。"
        "按证据回答，明确未执行或受阻部分，不输出秘密。\n\n" + task)
