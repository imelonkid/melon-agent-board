"""Resolve a local project alias without publishing paths or Git remote URLs."""

import os
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit

_PROJECT_NAME_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9_-]{1,48}")
_SCP_URL_RE = re.compile(r"^(?:[^/@]+@)?(?:\[[^\]]+\]|[^/:]+):(.*)$")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:/")
_STRIPPED_GIT_ENV_KEYS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")
_GIT_TIMEOUT_SECONDS = 5


def _run_git(cwd: Path, *args: str) -> str | None:
    env = {k: v for k, v in os.environ.items() if k not in _STRIPPED_GIT_ENV_KEYS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        result = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=_GIT_TIMEOUT_SECONDS,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    return result.stdout.strip() if result.returncode == 0 else None


def detect_project(cwd: str | os.PathLike[str] | None) -> str | None:
    """Prefer the origin name, then the checkout shared by all worktrees."""
    if not cwd:
        return None
    root = Path(cwd)
    common = _run_git(root, "rev-parse", "--git-common-dir")
    if not common:
        return None
    origin = _run_git(root, "remote", "get-url", "origin")
    if origin:
        if "://" in origin:
            try:
                path = unquote(urlsplit(origin).path)
            except ValueError:
                return None
        else:
            path = origin.replace('\\', "/")
            if not _WINDOWS_DRIVE_RE.match(path):
                match = _SCP_URL_RE.match(path)
                if match:
                    path = match.group(1)
        name = path.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    else:
        directory = (root / common).resolve()
        name = directory.parent.name if directory.name == ".git" else directory.name.removesuffix(".git")
    return name if _PROJECT_NAME_RE.fullmatch(name) else None
