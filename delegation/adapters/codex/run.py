"""One isolated Codex CLI review of authorized stdin text; no project access requested."""
import argparse
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from delegation.core import ControlError, Deadline, emit, terminate_process_group
from delegation.policy import apply_timeout, control_reader


MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,79}")
# Codex 0.166 always enables unified_exec. Disable shell access via shell_tool.
DISABLED = ("multi_agent", "multi_agent_v2", "shell_tool", "shell_snapshot",
            "apps", "plugins", "remote_plugin", "plugin_discovery_prefetch",
            "hooks", "memories", "image_generation", "view_image",
            "skill_search", "skill_mcp_dependency_install")


def arguments():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--engine", required=True, choices=["codex"])
    parser.add_argument("--model", required=True, action="append")
    parser.add_argument("--stage", required=True, choices=["review"])
    parser.add_argument("--cwd", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    if os.environ.get("MELON_BOARD_CODEX_CHILD"):
        parser.error("Codex 子会话不能再次派发任务")
    if not args.cwd.is_dir():
        parser.error("项目目录不存在")
    if len(args.model) != 1:
        parser.error("每轮只能指定一个模型")
    args.model = args.model[0]
    if not MODEL.fullmatch(args.model) or args.model in {"current", "auto"}:
        parser.error("请明确指定 Codex 模型")
    args.timeout_profile = args.idle_timeout = args.max_timeout = None
    apply_timeout(args, parser)
    task = sys.stdin.read().strip()
    if not task:
        parser.error("请从标准输入提供已授权的审核材料")
    args.prompt = ("仅复核下方的授权文本。禁止使用工具、读写文件、访问网络或转派任务。"
                   "不得声称已检查未提供的文件或已执行测试。\n" + task)
    return args


def command(model):
    cmd = ["codex", "exec", "--json", "--model", model, "--sandbox", "read-only",
           "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
           "--enable", "omit_skill_descriptions", "--enable", "skip_host_skill_discovery",
           "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
           "-c", "project_doc_max_bytes=0"]
    for feature in DISABLED:
        cmd.extend(["--disable", feature])
    return cmd + ["-"]


class Review:
    def __init__(self, args, timer):
        self.meta = dict(engine="codex", stage=args.stage, requested_model=args.model)
        self.timer = timer
        self.state = "thread.started"
        self.answer = ""
        self.usage = {}

    def consume(self, line):
        event = json.loads(line)
        if not isinstance(event, dict):
            raise ValueError("invalid event")
        kind = event.get("type")
        if kind in ("error", "turn.failed"):
            raise ValueError("CLI failure")
        if kind in ("thread.started", "turn.started", "turn.completed"):
            if self.state != kind:
                raise ValueError("unexpected lifecycle event")
            model = event.get("model")
            if isinstance(model, str) and MODEL.fullmatch(model):
                self.meta["selected_model"] = model
                if model != self.meta["requested_model"]:
                    raise ValueError("model mismatch")
            if kind == "thread.started":
                thread = event.get("thread_id")
                if not isinstance(thread, str) or not thread.strip():
                    raise ValueError("missing thread")
                self.meta["thread_id"] = thread
                emit("init", **self.meta, timeout=self.timer.snapshot())
                self.state = "turn.started"
            elif kind == "turn.started":
                self.state = "turn.completed"
            else:
                self.state = "done"
                usage = event.get("usage")
                if isinstance(usage, dict):
                    for name, key in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
                                      ("cached_input_tokens", "cache_read_tokens"),
                                      ("reasoning_output_tokens", "thinking_tokens"),
                                      ("total_tokens", "total_tokens")):
                        if type(usage.get(name)) is int and usage[name] >= 0:
                            self.usage[key] = usage[name]
        elif kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item")
            # Codex 0.166 emits this startup warning as an error item before the turn.
            if (self.state == "turn.started" and kind == "item.completed" and isinstance(item, dict)
                    and item.get("type") == "error" and isinstance(item.get("message"), str)
                    and item["message"].startswith("Under-development features enabled: ")):
                return
            if self.state != "turn.completed" or not isinstance(item, dict):
                raise ValueError("unexpected item")
            if item.get("type") not in ("agent_message", "reasoning", "todo_list"):
                raise ValueError("unexpected tool")
            if kind == "item.completed" and item["type"] == "agent_message":
                text = item.get("text")
                self.answer = text.strip() if isinstance(text, str) else ""


def stream(proc, review):
    # Bounded waits apply even when a child emits a partial line or closes stdout early.
    timer = review.timer
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        pending = b""
        while True:
            reason = timer.check()
            if reason:
                return reason
            delay = min(0.5, max(0, timer.end - time.monotonic()))
            if not selector.get_map():
                try:
                    proc.wait(timeout=delay)
                    return None
                except subprocess.TimeoutExpired:
                    continue
            if not selector.select(delay):
                continue
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                selector.unregister(proc.stdout)
                if pending.strip():
                    review.consume(pending)
                continue
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                if line.strip():
                    review.consume(line)


def main():
    args = arguments()
    timer = Deadline(args, control_reader())
    review = Review(args, timer)
    env = {k: os.environ[k] for k in ("PATH", "HOME", "CODEX_HOME", "LANG", "TMPDIR") if k in os.environ}
    env["MELON_BOARD_CODEX_CHILD"] = "1"
    problem = reason = None
    code = None
    try:
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryFile() as source:
            source.write(args.prompt.encode())
            source.seek(0)
            proc = subprocess.Popen(command(args.model), cwd=cwd, env=env, stdin=source,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
            try:
                reason = stream(proc, review)
            finally:
                terminate_process_group(proc)
                proc.stdout.close()
                code = proc.returncode
    except KeyboardInterrupt:
        reason = "stopped"
    except (OSError, ControlError, ValueError):
        problem = "最终状态未成功，Codex 启动、控制或事件校验失败"
    timeout = timer.snapshot()
    if reason:
        timeout["reason"] = reason
        problem = "人工停止" if reason == "stopped" else "超时"
    elif not problem:
        if code or review.state != "done":
            problem = "最终状态未成功"
        elif not review.answer:
            problem = "最终回答为空"
    emit("result", **review.meta, timeout=timeout, usage=review.usage, exit_code=code,
         status="ERROR" if problem else "SUCCESS", outcome="未完成" if problem else "待复核",
         response="" if problem else review.answer, problems=[problem] if problem else [])
    return int(bool(problem))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
