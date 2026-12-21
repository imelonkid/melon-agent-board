"""Isolated Claude Code drafts and reviews. No shell evaluation or project access."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time

from delegation.core import emit, terminate_process_group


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
    try:
        return review(args.prompt, args.requested_model, timer, args.stage)
    except ValueError:
        emit("error", message="请检查 Claude Code、Token Plan 环境或输出格式")
        return 2


def review(prompt, model, timer, stage):
    if (not re.fullmatch(r"auto|(?:qwen|deepseek|glm)[a-z0-9.-]+", model)
            or re.search("image|audio|video|tts|asr|realtime", model)):
        raise ValueError("仅支持 Token Plan 编码模型")
    command = ["claude", "--bare", "-p", "--model", model, "--output-format", "json",
               "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
    with tempfile.TemporaryDirectory() as cwd:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, cwd=cwd, env=plan_environment(), start_new_session=True)
        emit("init", engine="claude", stage=stage, timeout=timer.snapshot(), requested_model=model)
        reason = None
        try:
            while True:
                reason = timer.check()
                if reason:
                    break
                try:
                    output, _ = proc.communicate(prompt, timeout=min(1, max(.01, timer.end-time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    prompt = None
        finally:
            terminate_process_group(proc)
    snapshot = timer.snapshot()
    if reason:
        snapshot["reason"] = reason
    data = {}
    if not reason and proc.returncode == 0:
        for line in reversed(output.splitlines()):
            if line.startswith("{"):
                data = json.loads(line)
                break
    response = data.get("result")
    ok = data.get("type") == "result" and not data.get("is_error") and isinstance(response,str) and bool(response.strip())
    # The requested flag is not evidence of the CLI's selection. Token fields may overlap.
    reported = data.get("model")
    meta = {}
    if isinstance(reported, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,79}", reported):
        meta["selected_model"] = reported
    counts = data.get("usage") or {}
    usage = {k: counts[k] for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                    "cache_read_input_tokens", "total_tokens")
             if type(counts.get(k)) is int and counts[k] >= 0}
    emit("result", timeout=snapshot, requested_model=model, **meta, usage=usage, exit_code=proc.returncode,
         status="SUCCESS" if ok else "ERROR", outcome="待复核" if ok else "未完成",
         problems=[] if ok else ["Claude Code 未成功返回文本"], response=response if ok else "")
    return 0 if ok else 1
