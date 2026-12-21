"""Common event output, run deadlines, and subprocess cleanup."""
import json
import math
import os
import signal
import subprocess
import time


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
                if extra > self.extra:
                    self.end += extra - self.extra
                    self.limit += extra - self.extra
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
        if type(index) is not int or index < 0 or self.idle == self.limit:
            return
        rank = {"ACTIVE": 1, "DONE": 2}.get(state, 0)
        if rank <= self.steps.get(index, 0):
            return
        self.steps[index] = rank
        self.end = max(self.end, min(time.monotonic() + self.idle, self.start + self.limit))

    def snapshot(self):
        return dict(idle_seconds=self.idle, max_seconds=self.limit,
                    deadline_seconds=math.ceil(round(self.end - self.start, 6)),
                    grace_seconds=self.grace, grace_used=self.used, extra_seconds=self.extra,
                    version=self.version, profile=self.profile, controllable=bool(self.control))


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
