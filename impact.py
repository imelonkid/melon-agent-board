"""Compare timeout impact between two consecutive versions of one profile."""


def _summarize(rows, profile, version):
    """Deduplicate tasks of one (profile, version); any timeout marks the task."""
    if version < 0:
        return {"total": 0, "timeouts": 0}
    tasks = {}
    for row in rows:
        if row["profile"] != profile or row["version"] != version:
            continue
        task = row["task"]
        tasks[task] = tasks.get(task, False) or bool(row["timeout"])
    return {"total": len(tasks), "timeouts": sum(1 for t in tasks.values() if t)}


def compare(rows, profile, version):
    """Return before/after task+timeout counts and the timeout-rate delta.

    delta is the after-minus-before timeout rate in percentage points,
    rounded to 1 decimal, or None unless both sides have >= 3 tasks.
    version 0 has no previous version. Inputs are never modified.
    """
    before = _summarize(rows, profile, version - 1) if version > 0 else {"total": 0, "timeouts": 0}
    after = _summarize(rows, profile, version)
    delta = None
    if before["total"] >= 3 and after["total"] >= 3:
        rate_before = before["timeouts"] / before["total"] * 100.0
        rate_after = after["timeouts"] / after["total"] * 100.0
        delta = round(rate_after - rate_before, 1)
    return {"before": before, "after": after, "delta": delta}
