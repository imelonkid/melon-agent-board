#!/usr/bin/env python3
"""通过已授权的执行端委派一次任务。默认只读，--edit 路径明确请求编辑。"""
import argparse
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from delegation import sessions
from delegation.adapters import antigravity, claude_code
from delegation.core import ControlError, Deadline, RunFailure, emit
from delegation.policy import (
    PATCH_MODELS, STAGE_MODELS, add_timeout_options, apply_timeout, build_prompt, control_reader, resolve,
)

ADAPTERS = {"agy": antigravity, "claude": claude_code}


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--engine", choices=ADAPTERS)
    parser.add_argument("--cwd", required=True, type=Path, help="目标项目目录")
    parser.add_argument("--conversation", help="要追加的原会话 ID")
    parser.add_argument("--stage", choices=tuple(STAGE_MODELS)+tuple(PATCH_MODELS), help="任务阶段预设模型与权限")
    parser.add_argument("--model", help="显式指定模型 slug，优先于 --stage 预设")
    add_timeout_options(parser)
    parser.add_argument("--edit", type=Path, action="append", default=[],
                        help="仅在已授权时列出允许编辑的相对路径，可重复")
    parser.add_argument("--require-tool", action="append", default=[],
                        help="必须成功执行的工具名，可重复")
    parser.add_argument("--require-read", type=Path, action="append", default=[],
                        help="必须通过 read_file 读取的相对路径，可重复")
    return parser


def arguments():
    parser = make_parser()
    args = parser.parse_args()
    args.cwd = args.cwd.expanduser().resolve()
    if not args.cwd.is_dir():
        parser.error("请选择已有工作目录")
    try:
        resolve(args, parser, ADAPTERS)
        apply_timeout(args, parser)
    except sqlite3.Error:
        emit("error", engine=args.engine or "unknown", failure_code="launch", message="无法读取委派策略")
        sys.exit(2)
    task = sys.stdin.read().strip()
    if not task:
        parser.error("请从标准输入提供本次任务")
    args.prompt = build_prompt(args, task)
    return args


def run(args):
    args.binding = sessions.read_binding()
    if args.binding and args.engine == "agy":
        args.conversation = args.binding["provider"]
    timer = Deadline(args, control_reader())
    try:
        return ADAPTERS[args.engine].run(args, timer)
    except RunFailure as exc:
        emit("error", engine=args.engine, failure_code=exc.code, message=str(exc))
    except ControlError:
        emit("error", engine=args.engine, failure_code="execution", message="读取委派控制失败")
    except OSError as exc:
        emit("error", engine=args.engine, failure_code="permission" if isinstance(exc, PermissionError) else "launch",
             message="启动或读取执行端失败，请检查 CLI 和目录权限")
    return 2


if __name__ == "__main__":
    sys.exit(run(arguments()))
