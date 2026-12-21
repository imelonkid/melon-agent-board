"""Isolated Claude Code drafts and reviews. No shell evaluation or project access."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import uuid
from delegation import sessions

from delegation.core import (
    RunFailure, classify_error, emit, consume_stream, terminate_process_group, timeout_code,
)


def plan_environment():
    env = {k:os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
    for line in (Path.home()/".zsh/conf.d/claude.zsh").read_text().splitlines():
        if not line.strip().startswith("export ANTHROPIC_"):
            continue
        key, _, value = shlex.split(line, comments=True)[1].partition("=")
        if key in ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN"):
            match = re.fullmatch(r"\$\{?([A-Z_][A-Z_0-9]*)\}?", value)
            env[key] = os.getenv(match[1], "") if match else value
    if not re.fullmatch(r"https://token-plan\.cn-beijing\.maas\.aliyuncs\.com(?:/[a-zA-Z0-9/_-]*)?",env.get("ANTHROPIC_BASE_URL","")):
        raise ValueError("请检查 Token Plan 北京站地址")
    if not env.get("ANTHROPIC_AUTH_TOKEN") or "$" in env["ANTHROPIC_AUTH_TOKEN"]:
        raise ValueError("当前进程未继承 Token Plan 凭据")
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


def run(args, timer):
    model = args.requested_model
    if (not re.fullmatch(r"auto|(?:qwen|deepseek|glm)[a-z0-9.-]+", model)
            or re.search("image|audio|video|tts|asr|realtime", model)):
        raise RunFailure("permission", "仅支持 Token Plan 编码模型")
    try:
        env = plan_environment()
    except (FileNotFoundError, ValueError) as exc:
        raise RunFailure("auth", "请检查 Claude Code 的 Token Plan 配置") from exc
    command = ["claude", "--bare", "-p", "--model", model, "--output-format", "stream-json",
               "--verbose", "--tools", "", "--strict-mcp-config"]
    binding = args.binding
    if binding:
        provider = binding["provider"] or str(uuid.UUID(binding["slot"]))
        command += ["--resume" if binding["provider"] else "--session-id", provider]
    else:
        command.append("--no-session-persistence")
    meta = dict(engine="claude", requested_model=model, stage=args.stage)
    data = None

    def consume(line):
        nonlocal data
        item = json.loads(line)
        if not isinstance(item, dict) or data is not None:
            raise RunFailure("protocol", "Claude Code 事件顺序异常")
        kind = item.get("type")
        if kind == "error" or item.get("is_error") or item.get("error"):
            raise RunFailure(classify_error(item), "Claude Code 返回错误事件")
        if binding:
            if item.get("session_id") != provider:
                raise RunFailure("protocol", "Claude Code 未匹配指定会话")
            if kind == "system" and item.get("subtype") == "init":
                meta["conversation_id"] = provider
                emit("init", **meta, phase="waiting", timeout=timer.snapshot())
            elif kind in ("assistant", "result") and "conversation_id" not in meta:
                raise RunFailure("protocol", "Claude Code 未确认会话")
        if kind == "assistant":
            message = item.get("message")
            if not isinstance(message, dict):
                raise RunFailure("protocol", "Claude Code 回复格式异常")
            content = message.get("content")
            if not isinstance(content, list):
                raise RunFailure("protocol", "Claude Code 消息内容格式异常")
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    raise RunFailure("permission", "Claude Code 文本模式禁止工具调用")
                if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                    timer.response("claude", message.get("id"))
            reported = message.get("model")
        elif kind == "result":
            data = item
            reported = item.get("model")
        else:
            return
        if isinstance(reported, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,79}", reported):
            meta["selected_model"] = reported
            if model != "auto" and reported != model:
                raise RunFailure("model_mismatch", "Claude Code 模型与请求不符")

    failure = problem = reason = None
    with sessions.workspace(binding) as cwd, tempfile.TemporaryFile() as source:
        source.write(args.prompt.encode())
        source.seek(0)
        proc = subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd=cwd, env=env, start_new_session=True)
        try:
            if not binding:
                emit("init", **meta, phase="waiting", timeout=timer.snapshot())
            reason = consume_stream(proc, timer, consume)
        except RunFailure as exc:
            failure, problem = exc.code, str(exc)
        except ValueError:
            failure, problem = "protocol", "Claude Code 事件格式错误"
        finally:
            terminate_process_group(proc)
            proc.stdout.close()

    snapshot = timer.snapshot()
    if reason:
        snapshot["reason"] = reason
        failure = timeout_code(reason)
        problem = "人工停止" if reason == "stopped" else "超时"
    elif not failure:
        if proc.returncode:
            failure, problem = "execution", "Claude Code 退出异常"
        elif data is None:
            failure, problem = "protocol", "Claude Code 未返回最终结果"
        elif not isinstance(data.get("result"), str) or not data["result"].strip():
            failure, problem = "evidence", "最终回答为空"
    if failure:
        meta["failure_code"] = failure
    else:
        meta["phase"] = "responding"
    counts = data.get("usage") if data else None
    usage = {}
    if isinstance(counts, dict):
        usage = {k: counts[k] for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                         "cache_read_input_tokens", "total_tokens")
                 if type(counts.get(k)) is int and counts[k] >= 0}
    emit("result", timeout=snapshot, **meta, usage=usage, exit_code=proc.returncode,
         status="ERROR" if failure else "SUCCESS", outcome="未完成" if failure else "待复核",
         problems=[problem] if failure else [], response="" if failure else data["result"])
    return int(bool(failure))
