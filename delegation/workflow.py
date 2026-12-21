#!/usr/bin/env python3
"""多阶段委派验收本地记账脚本（仅状态机与下一步建议，不调用模型或 Git）。"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

PHASES = ("design", "roadmap", "implement", "review", "accept", "rework", "escalate", "replan", "ready")
AUTHORS = ("neon", "carbon", "codex", "claude")
IMPLEMENTERS = ("neon", "claude")
ORIGINS = ("implement", "rework", "escalate", "recheck")
REV_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
ISSUE_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")
MAX_STATE_BYTES = 65536
ARG_RULES: dict[str, tuple[tuple[str, ...], str, bool]] = {
    "start": ((), "none", False), "roadmap": ((), "none", False),
    "design": (("carbon", "neon"), "none", False), "submit": (AUTHORS, "req", False),
    "recheck": (AUTHORS, "req", False), "review": (("codex", "neon"), "req", True),
    "accept": (("codex",), "req", True), "status": ((), "opt", False),
}
HINTS = {
    "design": ("design", "carbon|neon", "待产出方案后记录 design"),
    "roadmap": ("roadmap", "codex", "待 Codex 审定拆解后记录 roadmap"),
    "implement": ("submit", "neon|claude", "待 Neon 或 Claude 实现初版并核验哈希后 submit"),
    "accept": ("accept", "codex", "审查已通过，待 Codex 验收当前 rev"),
    "rework": ("submit", "neon|claude", "待 Neon 或 Claude 返工提交新哈希（受阻不提交，用 status 查看）"),
    "escalate": ("submit", "codex", "已自动升级，待 Codex 接手修复并提交新哈希"),
    "replan": ("replan", "codex", "升级修复再失败，流程终止请重规划；不要自动发布"),
    "ready": ("pr", "codex", "已双通过，可核对 status --rev 后提 PR；变更请走 recheck；不要自动发布"),
}


class WfError(Exception):
    """工作流校验或存储错误。"""


def ensure(ok: bool, msg: str) -> None:
    if not ok:
        raise WfError(msg)


def is_rev(val: Any) -> bool:
    return isinstance(val, str) and bool(REV_RE.fullmatch(val))


def reviewer_for(author: str) -> str:
    return "neon" if author in ("codex", "claude") else "codex"


def is_private(st: os.stat_result) -> bool:
    return st.st_uid == os.getuid() and (st.st_mode & 0o077) == 0


@contextmanager
def locked_target(raw: str, cwd: Path, exclusive: bool) -> Iterator[Path]:
    ensure(bool(raw and raw.strip()) and not raw.endswith(("/", os.sep)) and os.path.basename(raw) not in ("", ".", ".."),
           "--state 必须指向普通文件路径")
    p = Path(raw)
    try:
        parent = p.parent.resolve(strict=True)
        fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError as exc:
        raise WfError("状态文件所在目录必须已存在且可访问") from exc
    try:
        st = os.fstat(fd)
        ensure(stat.S_ISDIR(st.st_mode) and is_private(st), "状态文件目录必须为当前用户私有目录（权限 0700）")
        repo = next((d for d in (cwd, *cwd.parents) if (d / ".git").exists()), cwd)
        target = parent / p.name
        ensure(not (parent.is_relative_to(repo) or target.is_relative_to(repo) or target.is_relative_to(cwd)),
               "状态文件必须位于当前仓库之外")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        except OSError as exc:
            raise WfError(f"无法锁定状态目录: {exc.strerror or exc}") from exc
        yield target
    finally:
        os.close(fd)


def read_state(target: Path) -> dict[str, Any]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(target, flags), "rb") as f:
            st = os.fstat(f.fileno())
            ensure(stat.S_ISREG(st.st_mode) and is_private(st), "状态路径必须为当前用户私有普通文件（权限 0600）")
            raw = f.read(MAX_STATE_BYTES + 1)
    except OSError as exc:
        raise WfError(f"无法读取状态文件: {exc.strerror or exc}") from exc
    ensure(len(raw) <= MAX_STATE_BYTES, "状态文件过大，拒绝读取")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WfError("状态文件 JSON 格式损坏") from exc
    ensure(isinstance(data, dict), "状态文件内容非法")
    return data


def write_state(target: Path, state: dict[str, Any], *, exclusive: bool) -> None:
    ensure(not (exclusive and os.path.lexists(target)), "状态文件已存在，禁止覆盖")
    tmp = ""
    try:
        fd, tmp = tempfile.mkstemp(prefix=".wf-", dir=target.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if exclusive:
            os.link(tmp, target)
        else:
            os.replace(tmp, target)
    except FileExistsError as exc:
        raise WfError("状态文件已存在，禁止覆盖") from exc
    except OSError as exc:
        raise WfError(f"写入状态文件失败: {exc.strerror or exc}") from exc
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def validate_state(st: dict[str, Any], issue: str, cwd_hash: str) -> None:
    ensure(type(st.get("version")) is int and st.get("version") == 1, "状态文件版本不兼容")
    ensure(st.get("issue") == issue, "状态文件绑定问题与 --issue 不匹配，禁止串改")
    ensure(st.get("cwd_hash") == cwd_hash, "当前工作目录与状态文件绑定不一致")
    phase, designer, retries, escalated = st.get("phase"), st.get("designer"), st.get("retries"), st.get("escalated")
    author, rev, origin, revs = st.get("author"), st.get("rev"), st.get("origin"), st.get("submitted_revs")
    ensure(
        phase in PHASES and (designer is None or designer in ("carbon", "neon"))
        and type(retries) is int and 0 <= retries <= 2 and type(escalated) is bool
        and (author is None or author in AUTHORS) and (rev is None or is_rev(rev))
        and (origin is None or origin in ORIGINS)
        and isinstance(revs, list) and all(is_rev(r) for r in revs) and len(set(revs)) == len(revs),
        "状态文件字段非法",
    )
    ensure((phase == "design") == (designer is None), "状态文件设计者信息与阶段不一致")
    ensure(escalated or not (retries >= 2 or phase in ("escalate", "replan") or origin == "escalate"), "状态文件升级标记不一致")
    ensure(not (phase == "rework" and (retries >= 2 or escalated)), "已升级状态不得处于普通返工阶段")
    ensure(not (phase in ("design", "roadmap", "implement") and (author or rev or origin or revs)), "初始阶段不应包含提交记录")
    ensure(not (phase in ("review", "accept", "ready") and (not author or not rev or not origin or rev not in revs)), "状态文件缺少当前提交信息")
    ensure(origin != "escalate" or author == "codex", "升级修复提交作者必须为 codex")
    ensure(origin not in ("implement", "rework") or author in IMPLEMENTERS, "初版与普通返工提交作者必须为 neon 或 claude")


def apply_fail(st: dict[str, Any]) -> None:
    origin = st["origin"]
    if origin == "implement":
        st["phase"] = "rework"
    elif origin == "rework":
        st["retries"] += 1
        st["phase"] = "escalate" if st["retries"] >= 2 else "rework"
        st["escalated"] = st["escalated"] or st["retries"] >= 2
    elif origin == "escalate":
        st["phase"] = "replan"
    elif origin == "recheck":
        st["phase"] = "escalate" if (st["retries"] >= 2 or st["escalated"]) else "rework"
    else:
        raise WfError("提交来源异常，无法回退")


def transition(st: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    phase, act = st["phase"], args.action
    if act == "design":
        ensure(phase == "design", f"当前阶段 {phase} 不允许 design")
        st["designer"], st["phase"] = args.by, "roadmap"
    elif act == "roadmap":
        ensure(phase == "roadmap", f"当前阶段 {phase} 不允许 roadmap")
        st["phase"] = "implement"
    elif act in ("submit", "recheck"):
        if act == "submit":
            ensure(phase in ("implement", "rework", "escalate"), f"当前阶段 {phase} 不允许 submit")
            ensure(phase == "escalate" or args.by in IMPLEMENTERS, "初版与普通返工仅允许 neon 或 claude 提交")
            ensure(phase != "escalate" or args.by == "codex", "升级修复仅允许 codex 提交")
            origin = phase
        else:
            ensure(phase == "ready", f"当前阶段 {phase} 不允许 recheck（仅 ready 阶段允许）")
            origin = "recheck"
        ensure(args.rev not in st["submitted_revs"], "相同 HASH 不可重复提交")
        st.update(origin=origin, author=args.by, rev=args.rev, phase="review")
        st["submitted_revs"].append(args.rev)
    elif act in ("review", "accept"):
        ensure(phase == act, f"当前阶段 {phase} 不允许 {act}")
        ensure(args.rev == st["rev"], f"{act} 的 --rev 与当前版本不匹配")
        if act == "review":
            expected = reviewer_for(st["author"])
            ensure(args.by == expected, f"当前作者为 {st['author']}，必须由 {expected} 审查")
        if args.verdict == "pass":
            st["phase"] = "accept" if act == "review" else "ready"
        else:
            apply_fail(st)
    else:
        raise WfError(f"不支持的变更操作: {act}")
    return st


def next_hint(st: dict[str, Any]) -> dict[str, str]:
    if st["phase"] == "review":
        r = reviewer_for(st["author"])
        return {"action": "review", "model": r, "note": f"待 {r} 审查当前 rev"}
    act, model, note = HINTS[st["phase"]]
    return {"action": act, "model": model, "note": note}


def parse_and_validate(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="委派验收本地状态机（只记账不执行模型/Git）")
    p.add_argument("action", choices=tuple(ARG_RULES))
    p.add_argument("--state", required=True, help="仓库外状态文件路径")
    p.add_argument("--issue", required=True, help="绑定的问题标识")
    p.add_argument("--by", choices=AUTHORS, help="实际作者或执行角色")
    p.add_argument("--rev", help="40 或 64 位小写十六进制版本摘要")
    p.add_argument("--verdict", choices=("pass", "fail"), help="审查或验收结论")
    args = p.parse_args(argv)
    ensure(bool(ISSUE_RE.fullmatch(args.issue)) and ".." not in args.issue and args.issue != ".",
           "--issue 仅允许 1~128 位字母数字点下划线短横线，禁止路径或空白")
    ensure(args.rev is None or is_rev(args.rev), "--rev 必须为 40 或 64 位小写十六进制摘要")
    by_ok, rev_mode, need_verdict = ARG_RULES[args.action]
    ensure((args.by in by_ok) if by_ok else (args.by is None), f"{args.action} 的 --by 参数不合法")
    ensure(args.rev is None if rev_mode == "none" else (bool(args.rev) if rev_mode == "req" else True),
           f"{args.action} 的 --rev 参数不合法")
    ensure(bool(args.verdict) == need_verdict, f"{args.action} 的 --verdict 参数不合法")
    return args


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_and_validate(sys.argv[1:] if argv is None else argv)
        cwd = Path.cwd().resolve()
        cwd_hash = hashlib.sha256(str(cwd).encode("utf-8")).hexdigest()
        with locked_target(args.state, cwd, exclusive=args.action != "status") as target:
            if args.action == "start":
                st: dict[str, Any] = {
                    "version": 1, "issue": args.issue, "cwd_hash": cwd_hash, "phase": "design",
                    "designer": None, "retries": 0, "escalated": False, "author": None,
                    "rev": None, "origin": None, "submitted_revs": [],
                }
                write_state(target, st, exclusive=True)
            else:
                st = read_state(target)
                validate_state(st, args.issue, cwd_hash)
                if args.action == "status":
                    if args.rev is not None:
                        ensure(st["phase"] == "ready", f"当前阶段为 {st['phase']}，非 ready 状态")
                        ensure(st["rev"] == args.rev, "当前版本摘要与已验收 rev 不匹配")
                else:
                    write_state(target, transition(st, args), exclusive=False)
        out = {
            "issue": st["issue"], "phase": st["phase"], "designer": st["designer"],
            "retries": st["retries"], "author": st["author"], "rev": st["rev"], "next": next_hint(st),
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except WfError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
