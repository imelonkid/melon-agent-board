"""Common event output, run deadlines, and subprocess cleanup."""
import json
import math
import os
import selectors
import signal
import subprocess
import time


MAX_EXTENDED_SECONDS = 86400


class RunFailure(Exception):
    """Only fixed local messages, never a raw event from a provider."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def classify_error(value):
    """Classify explicit provider errors, never inspect prompts or answers."""
    text = str(value).lower()
    if any(marker in text for marker in ("authentication", "unauthorized", "invalid_api_key",
                                          "invalid api key", "not logged in", "please log in")):
        return "auth"
    if any(marker in text for marker in ("permission", "operation not permitted", "forbidden",
                                          "access denied", "denied_actions")):
        return "permission"
    return "execution"


def timeout_code(reason):
    return "stopped" if reason == "stopped" else "timeout_" + reason


class ControlError(Exception):
    """The runtime could not read a stop or extension request."""


def emit(event, **fields):
    print(json.dumps(dict(event=event, **fields), ensure_ascii=False), flush=True)


class Deadline:
    """A turn may renew its idle window but never its absolute deadline."""

    def __init__(self, args, control=None):
        self.start = time.monotonic()
        self.idle = args.idle_timeout
        self.limit = args.max_timeout
        self.fixed = self.idle == self.limit
        self.end = self.start + self.idle
        self.steps = {}
        self.grace = args.grace
        self.used = False
        self.extra = 0
        self.version = args.version
        self.profile = args.timeout_profile
        self.control = control
        self.next_check = 0

    def check(self):
        now = time.monotonic()
        if self.control and (now >= self.next_check or now >= self.end):
            self.next_check = now + 1
            row = self.control()
            if row:
                extra, stop = row
                if stop:
                    return "stopped"
                if not self.fixed and extra > self.extra:
                    added = extra - self.extra
                    if self.limit + added > MAX_EXTENDED_SECONDS:
                        raise ControlError("人工加时后的总时限不得超过 24 小时")
                    self.end += added
                    self.limit += added
                    self.extra = extra
                    emit("timeout_update", timeout=self.snapshot())
        if now >= self.end:
            if self.end >= self.start + self.limit:
                return "limit"
            if self.used or not self.grace:
                return "idle"
            self.end = min(self.end + self.grace, self.start + self.limit)
            self.used = True
            emit("timeout_update", timeout=self.snapshot())

    def progress(self, step):
        index, state = step.get("step_index"), step.get("state")
        if type(index) is int and index >= 0:
            return self.advance(index, state)
        return False

    def advance(self, index, state):
        """First ACTIVE and DONE for each verified step. Replays never renew."""
        rank = {"ACTIVE": 1, "DONE": 2}.get(state, 0)
        if rank <= self.steps.get(index, 0):
            return False
        self.steps[index] = rank
        if not self.fixed:
            self.end = max(self.end, min(time.monotonic() + self.idle, self.start + self.limit))
        return True

    def response(self, engine, item_id, state="DONE"):
        if isinstance(item_id, str) and item_id.strip() and self.advance(item_id, state):
            emit("step_update", engine=engine, phase="responding" if state == "DONE" else "waiting",
                 state=state, kind="agent_response", timeout=self.snapshot())

    def snapshot(self):
        return dict(mode="fixed" if self.fixed else "dynamic", idle_seconds=self.idle, max_seconds=self.limit,
                    deadline_seconds=math.ceil(round(self.end - self.start, 6)),
                    grace_seconds=self.grace, grace_used=self.used, extra_seconds=self.extra,
                    version=self.version, profile=self.profile, controllable=bool(self.control))


def consume_stream(proc, timer, consume):
    # Bounded waits apply even when a child emits a partial line or closes stdout early.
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
                    consume(pending)
                continue
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                if time.monotonic() >= timer.end:
                    reason = timer.check()
                    if reason:
                        return reason
                if line.strip():
                    consume(line)


def terminate_process_group(proc):
    """Reap a start_new_session child and any helpers still holding its pipes."""
    pgid = proc.pid
    if pgid <= 1 or pgid == os.getpgrp():
        raise ValueError("拒绝终止非独立的进程组")
    if proc.poll() is None:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            proc.wait()
            return
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            return

    # The leader has been reaped. A live process at that PID now belongs to
    # someone else. Without a leader the old group may still have descendants.
    try:
        os.getpgid(pgid)
    except ProcessLookupError:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
