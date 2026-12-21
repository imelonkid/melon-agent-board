"""Antigravity stream parser and isolated single-turn execution."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from delegation.core import (
    ControlError, RunFailure, classify_error, emit, consume_stream, terminate_process_group, timeout_code,
)


class Turn:
    def __init__(self, args, timer):
        self.args = args
        self.timer = timer
        self.timeout_reason = None
        self.failure = None
        self.cid = None
        self.model = None
        self.completed = set()
        self.swarm_dispatch_steps = set()
        self.swarm_dispatch_names = set()
        self.unread = {(args.cwd / path).resolve() for path in args.require_read}
        self.problems = []
        self.result = None
        self.diagnostics = set()
        self.models = set()

    def fail(self, code, description):
        self.failure = self.failure or code
        self.problems.append(description)

    def consume(self, raw):
        line = raw.decode("utf-8", errors="replace")
        # 某些版本会把启动日志混入输出。不要转发原始参数、工具输出或登录链接。
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            if line.lstrip().startswith("{"):
                self.fail("protocol", "事件 JSON 不完整")
            if "authentication required" in line.lower():
                self.diagnostics.add("agy 请求登录")
            return
        if not isinstance(item, dict):
            return
        event = item.get("event")
        if self.result is not None and event in ("init", "step_update", "result"):
            raise RunFailure("protocol", "单轮委派在最终结果之后收到额外步骤或结果")
        if self.cid and item.get("conversation_id", self.cid) != self.cid:
            raise RunFailure("protocol", "事件不属于本次会话")
        if event == "init":
            init_data = item["init"]
            cid = item.get("conversation_id")
            cwd = init_data["cwd"]
            if not cid or self.cid or (self.args.conversation and self.args.conversation != cid):
                raise RunFailure("protocol", "会话 ID 缺失、重复或与指定会话不符")
            if not cwd or Path(cwd).resolve() != self.args.cwd:
                raise RunFailure("protocol", "实际工作目录与目标项目不符")
            raw_model = init_data.get("model")
            actual_model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None
            if self.args.requested_model:
                if not actual_model:
                    raise RunFailure("protocol", "init 事件缺少实际模型信息")
                if actual_model != self.args.requested_model:
                    raise RunFailure("model_mismatch", "实际模型与请求模型不符")
            self.cid = cid
            self.model = actual_model
            emit("init", engine="agy", phase="waiting", timeout=self.timer.snapshot(),
                 conversation_id=cid, cwd=cwd, stage=self.args.stage,
                 requested_model=self.args.requested_model, model=self.model)
        elif event == "step_update":
            step = item["step_update"]
            if not self.cid or step.get("conversation_id", self.cid) != self.cid:
                raise RunFailure("protocol", "步骤不属于本次会话")
            state = step.get("state")
            tool = step.get("tool_name")
            raw_info = step.get("tool_info")
            info = raw_info if isinstance(raw_info, dict) else {}
            if state in ("ERROR", "FAILED", "DENIED", "CANCELLED") or step.get("error") or info.get("error"):
                failure = "permission" if state == "DENIED" else classify_error(step.get("error") or info.get("error"))
                self.fail(failure, "步骤失败" + (" swarm" if tool == "swarm" else ""))
                return
            if tool and state == "DONE":
                self.completed.add(tool)
                if tool == "swarm":
                    step_index = step.get("step_index")
                    params = info.get("parameters")
                    action = params.get("action") if isinstance(params, dict) else None
                    raw_name = params.get("name") if isinstance(params, dict) else None
                    name = raw_name.strip() if isinstance(raw_name, str) else ""
                    if (
                        isinstance(step_index, int)
                        and not isinstance(step_index, bool)
                        and action == "add"
                        and name
                        and step_index not in self.swarm_dispatch_steps
                        and name not in self.swarm_dispatch_names
                    ):
                        self.swarm_dispatch_steps.add(step_index)
                        self.swarm_dispatch_names.add(name)
            if tool or state == "DONE":
                data = dict(step=step.get("step_index"), kind=step.get("step_type"), state=state)
                if tool:
                    data["tool"] = tool
                if tool == "read_file":
                    params = info.get("parameters")
                    path = params.get("Path") if isinstance(params, dict) else None
                    if isinstance(path, str) and path:
                        resolved = (self.args.cwd / path).resolve()
                        if state == "DONE":
                            self.unread.discard(resolved)
                        data["file"] = (str(resolved.relative_to(self.args.cwd))
                                        if self.args.cwd in resolved.parents else "项目外文件")
                phase = "waiting"
                if tool:
                    if state == "ACTIVE":
                        phase = "reading" if tool == "read_file" else "tool"
                    self.timer.progress(step)
                elif step.get("step_type") == "agent_response":
                    phase = "responding"
                    self.timer.progress(step)
                emit("step_update", engine="agy", phase=phase, timeout=self.timer.snapshot(), **data)
        elif event == "result":
            result = item["result"]
            if not self.cid and result.get("status") == "ERROR":
                # CLI 恢复历史失败时只返回 result。保留失败状态，不接纳未核验的回答。
                error = str(result.get("error", "")).lower()
                if self.args.conversation and "conversation" in error and "not found" in error:
                    self.fail("execution", "找不到指定的历史会话，未自动改用其他会话")
                else:
                    self.fail(classify_error(error), "agy 在建立会话前失败")
                self.result = {"status": "ERROR", "duration_seconds": result.get("duration_seconds")}
                return
            if not self.cid or self.cid != result.get("conversation_id"):
                raise RunFailure("protocol", "最终结果未匹配到唯一会话")
            self.result = result
        elif event == "error":
            self.fail(classify_error(item), "agy 返回错误事件")

    def finish(self, code):
        result = self.result or {}
        if result.get("denied_actions"):
            self.fail("permission", "存在被拒绝的操作")
        if result.get("error") or result.get("errors"):
            self.fail(classify_error(result.get("error") or result.get("errors")), "最终结果包含错误")
        if code:
            self.fail("execution", f"agy 退出码 {code}")
        if not self.result:
            self.fail("protocol", "未收到最终 result")
        elif result.get("status") != "SUCCESS":
            self.fail("execution", "最终状态未成功")
        response = result.get("response")
        if result.get("status") == "SUCCESS" and (not isinstance(response, str) or not response.strip()):
            self.fail("evidence", "最终回答为空")
        missing = sorted(set(self.args.require_tool) - self.completed)
        if missing:
            self.fail("evidence", "未完成指定工具调用")
        if self.args.stage == "swarm" and len(self.swarm_dispatch_steps) < 2:
            self.fail(
                "evidence", "阶段 swarm 缺少并行派发证据（仅代表已派发待复核，需至少 2 个不同 step_index 且不同非空 name 的"
                f" swarm action=add DONE，实际 {len(self.swarm_dispatch_steps)}）"
            )
        for path in sorted(self.unread):
            self.fail("evidence", f"缺少读取记录 {path.relative_to(self.args.cwd)}")
        metadata = {"selected_model": next(iter(self.models))} if len(self.models) == 1 else {}
        # 只取最终汇总，避免重复累计 step_update 的计数。
        usage = result.get("usage")
        if isinstance(usage, dict):
            counts = {k: usage[k] for k in ("input_tokens", "output_tokens", "thinking_tokens",
                                            "cache_read_tokens", "total_tokens")
                      if type(usage.get(k)) is int and usage[k] >= 0}
            if counts:
                metadata["usage"] = counts
        timeout = self.timer.snapshot()
        if self.timeout_reason:
            timeout["reason"] = self.timeout_reason
        if self.problems:
            if self.failure in ("execution", "protocol") and "agy 请求登录" in self.diagnostics:
                self.failure = "auth"
            elif self.failure in ("execution", "protocol") and "宿主限制了本地操作" in self.diagnostics:
                self.failure = "permission"
            metadata["failure_code"] = self.failure or "unknown"
        else:
            metadata["phase"] = "responding"
        emit("result", engine="agy", timeout=timeout, **metadata, conversation_id=self.cid, stage=self.args.stage,
             requested_model=self.args.requested_model, model=self.model,
             status=result.get("status"), exit_code=code,
             duration_seconds=result.get("duration_seconds"), tools=sorted(self.completed),
             outcome="未完成" if self.problems else "待复核", problems=self.problems,
             warnings=sorted(self.diagnostics), response=response if not self.problems else "")
        return int(bool(self.problems))


def run(args, timer):
    agy = shutil.which("agy") or str(Path.home() / ".local/bin/agy")
    command = [agy, "--mode", "accept-edits" if args.edit else "plan",
               "--output-format", "stream-json", "--print-timeout", f"{args.max_timeout}s" if args.timeout is not None else "0s"]
    if args.requested_model:
        command.extend(["--model", args.requested_model])
    if args.conversation:
        command.extend(["--conversation", args.conversation])
    turn = Turn(args, timer)
    with tempfile.TemporaryDirectory(prefix="agy-delegate-") as temp:
        log = Path(temp) / "cli.log"
        command.extend(["--log-file", str(log), "-p", args.prompt])
        errors = Path(temp) / "stderr"
        with errors.open("wb") as err:
            proc = subprocess.Popen(command, cwd=args.cwd, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=err,
                                    start_new_session=True)
        try:
            reason = consume_stream(proc, timer, turn.consume)
            if reason:
                turn.timeout_reason = reason
                label = {"idle": "超时（长时间无有效进展）", "limit": "超时（达到总时限）",
                         "stopped": "人工停止"}[reason]
                turn.fail(timeout_code(reason), label + "，需核对已发生的操作")
        except ControlError:
            turn.fail("execution", "读取委派控制失败")
        except RunFailure as exc:
            turn.fail(exc.code, str(exc))
        except (ValueError, KeyError, TypeError, AttributeError):
            turn.fail("protocol", "事件格式异常")
        finally:
            terminate_process_group(proc)
            proc.stdout.close()
        with errors.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if "operation not permitted" in line.lower():
                    turn.diagnostics.add("宿主限制了本地操作")
                if "authentication required" in line.lower():
                    turn.diagnostics.add("agy 请求登录")
        if log.is_file():
            with log.open(encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    # AGY 1.6.0 的 stream-json 没有模型名。只保留本轮明确送往后端的选择。
                    match = re.search(
                        r'(?:^|\] )Propagating selected model override to backend: label="([A-Za-z0-9][A-Za-z0-9 ._()+-]{0,79})"\s*$',
                        line,
                    )
                    if match:
                        turn.models.add(match[1])
                    if "Failed to save message" in line or "failed to create persistent trajectory" in line:
                        turn.diagnostics.add("会话历史保存异常，追加前请核实能否恢复")
    return turn.finish(proc.returncode)
