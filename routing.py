"""Shared executor location and allowed low-risk coding stages."""
import os
from pathlib import Path

FLAGSHIPS = {"qwen4-max", "deepseek-v4-pro"}
PATCHES = {"small":"小型编码","unit":"单元测试","fix":"局部修复"}


def skill_root():
    home = os.environ.get("CODEX_HOME") or Path.home() / ".codex"
    return Path(home).expanduser().resolve() / "skills/antigravity-delegate"


def delegate_script():
    return skill_root() / "scripts/delegate.py"
