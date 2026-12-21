"""Local optimization rules."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

MAX_LIMIT_MINUTES = 1440
IDLE_STEP_MINUTES = 2
LIMIT_STEP_MINUTES = 5
MIN_TOTAL_TASKS = 3
MIN_TIMEOUT_TASKS = 2
MIN_TIMEOUT_RATIO_NUM = 3
MIN_TIMEOUT_RATIO_DEN = 10


def recommend(
    rows: Sequence[Mapping[str, Any]],
    profiles: Mapping[str, Mapping[str, int]],
    version: int,
) -> list[dict[str, Any]]:
    """Return timeout adjustment recommendations per profile for a given version."""
    all_tasks_by_profile: dict[str, set[str]] = {}
    idle_tasks_by_profile: dict[str, set[str]] = {}
    limit_tasks_by_profile: dict[str, set[str]] = {}

    for row in rows:
        row_version = row.get("version")
        if isinstance(row_version, bool) or row_version != version:
            continue

        profile = row.get("profile")
        if not isinstance(profile, str) or profile not in profiles:
            continue

        task = row.get("task")
        if not isinstance(task, str) or not task:
            continue

        all_tasks_by_profile.setdefault(profile, set()).add(task)

        reason = row.get("reason")
        if reason == "idle":
            idle_tasks_by_profile.setdefault(profile, set()).add(task)
        elif reason == "limit":
            limit_tasks_by_profile.setdefault(profile, set()).add(task)

    recommendations: list[dict[str, Any]] = []
    for profile, config in profiles.items():
        all_tasks = all_tasks_by_profile.get(profile)
        if not all_tasks:
            continue

        total = len(all_tasks)
        if total < MIN_TOTAL_TASKS:
            continue

        idle_tasks = idle_tasks_by_profile.get(profile, set())
        limit_tasks = limit_tasks_by_profile.get(profile, set())
        timeout_tasks = idle_tasks | limit_tasks
        count = len(timeout_tasks)

        if count < MIN_TIMEOUT_TASKS:
            continue
        if count * MIN_TIMEOUT_RATIO_DEN < total * MIN_TIMEOUT_RATIO_NUM:
            continue

        if len(idle_tasks) > len(limit_tasks):
            field = "idle"
            current = int(config["idle"])
            cap = int(config["limit"]) - int(config["grace"])
            suggested = min(current + IDLE_STEP_MINUTES, cap)
        else:
            field = "limit"
            current = int(config["limit"])
            suggested = min(current + LIMIT_STEP_MINUTES, MAX_LIMIT_MINUTES)

        if suggested <= current:
            continue

        recommendations.append(
            {
                "profile": profile,
                "field": field,
                "value": suggested,
                "total": total,
                "count": count,
                "tasks": sorted(timeout_tasks),
            }
        )

    return recommendations
