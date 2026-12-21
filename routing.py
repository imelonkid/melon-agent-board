"""Trusted entry points bundled with this checkout. No discovery inside target projects."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "delegation"
FLAGSHIPS = {"qwen4-max", "deepseek-v4-pro"}
PATCHES = {"small":"小型编码","unit":"单元测试","fix":"局部修复"}
ENGINES = {"agy": "Antigravity", "claude": "Claude Code", "codex": "Codex"}
SCRIPTS = {"agy": ROOT / "delegate.py", "claude": ROOT / "delegate.py",
           "codex": ROOT / "adapters/codex/run.py"}


def delegate_script(engine="agy"):
    return SCRIPTS[engine]
