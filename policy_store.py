"""基于 SQLite 的超时策略版本存储。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from os import PathLike
from pathlib import Path
from typing import Any
from copy import deepcopy

DEFAULT_PROFILES: dict[str, dict[str, int]] = {
    "review": {"idle": 5, "limit": 10, "grace": 2},
    "implement": {"idle": 10, "limit": 20, "grace": 3},
    "complex": {"idle": 15, "limit": 30, "grace": 5},
    "assets": {"idle": 20, "limit": 40, "grace": 5},
}

_PROFILE_NAMES = frozenset(DEFAULT_PROFILES.keys())
_FIELD_NAMES = frozenset(("idle", "limit", "grace"))
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS timeout_versions (
    version INTEGER PRIMARY KEY AUTOINCREMENT,
    profiles TEXT NOT NULL,
    at TEXT,
    source TEXT
)
"""


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_profiles(profiles):
    if not isinstance(profiles, dict) or set(profiles) != _PROFILE_NAMES:
        raise ValueError("需要提供全部四个档位")
    for name, cfg in profiles.items():
        if not isinstance(cfg, dict) or set(cfg) != _FIELD_NAMES:
            raise ValueError(f"{name} 的字段不匹配")
        if any(type(v) is not int for v in cfg.values()):
            raise ValueError("时限必须为整数分钟")
        idle, limit, grace = cfg["idle"], cfg["limit"], cfg["grace"]
        if not 1 <= idle <= limit <= 1440:
            raise ValueError("无进展时限须在 1 分钟和总上限之间，总上限最多 1440 分钟")
        if not 0 <= grace <= limit - idle:
            raise ValueError("宽限不得为负或超过总上限与无进展时限之差")
    return profiles


def _build_policy_dict(
    rows: list[tuple[int, str, str | None, str | None]],
) -> dict[str, Any]:
    history = [
        {
            "version": version,
            "profiles": json.loads(profiles_json),
            "at": at,
            "source": source,
        }
        for version, profiles_json, at, source in rows
    ]
    if history:
        version = history[0]["version"]
        profiles = deepcopy(history[0]["profiles"])
    else:
        version = 0
        profiles = deepcopy(DEFAULT_PROFILES)

    return {
        "version": version,
        "profiles": profiles,
        "defaults": deepcopy(DEFAULT_PROFILES),
        "history": history,
    }


def load_policy(path: str | PathLike[str] | None) -> dict[str, Any]:
    if path is None or not Path(path).exists():
        return _build_policy_dict([])
    db_path = Path(path)

    with closing(sqlite3.connect(str(db_path), timeout=3.0)) as conn:
        try:
            rows = conn.execute(
                "SELECT version, profiles, at, source "
                "FROM timeout_versions ORDER BY version DESC"
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return _build_policy_dict([])
            raise

    return _build_policy_dict(rows)


def update_policy(
    path: str | PathLike[str],
    expected_version: int,
    *,
    profiles: dict[str, dict[str, int]] | None = None,
    rollback: int | None = None,
) -> dict[str, Any]:
    if not _is_strict_int(expected_version) or expected_version < 0:
        raise ValueError("期望版本号必须是非负整数")

    if (profiles is None) == (rollback is None):
        raise ValueError("profiles 与 rollback 必须且只能提供其中一项")

    validated_profiles: dict[str, dict[str, int]] | None = None
    if profiles is not None:
        validated_profiles = _validate_profiles(profiles)
    else:
        if not _is_strict_int(rollback) or rollback < 0:
            raise ValueError("回滚目标版本号必须是非负整数")

    db_path = Path(path)
    if not db_path.exists():
        if expected_version != 0:
            raise RuntimeError(
                f"版本已过期：期望版本 {expected_version}，当前版本 0"
            )
        if rollback is not None and rollback > 0:
            raise ValueError(f"回滚目标版本不存在：{rollback}")

    db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    with closing(
        sqlite3.connect(str(db_path), timeout=3.0, isolation_level=None)
    ) as conn:
        conn.execute(_SCHEMA_SQL)
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT version FROM timeout_versions ORDER BY version DESC LIMIT 1"
            ).fetchone()
            current_version = row[0] if row is not None else 0

            if current_version != expected_version:
                raise RuntimeError(
                    f"版本已过期：期望版本 {expected_version}，当前版本 {current_version}"
                )

            if validated_profiles is not None:
                next_profiles = validated_profiles
                source = "update"
            else:
                assert rollback is not None
                if rollback == 0:
                    next_profiles = deepcopy(DEFAULT_PROFILES)
                else:
                    target = conn.execute(
                        "SELECT profiles FROM timeout_versions WHERE version = ?",
                        (rollback,),
                    ).fetchone()
                    if target is None:
                        raise ValueError(f"回滚目标版本不存在：{rollback}")
                    next_profiles = _validate_profiles(json.loads(target[0]))
                source = f"rollback:{rollback}"

            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO timeout_versions (profiles, at, source) VALUES (?, ?, ?)",
                (json.dumps(next_profiles, sort_keys=True), now_iso, source),
            )
            rows = conn.execute(
                "SELECT version, profiles, at, source "
                "FROM timeout_versions ORDER BY version DESC"
            ).fetchall()

    return _build_policy_dict(rows)
