"""Public event vocabulary. Do not copy provider messages to the event log."""

PHASES = ("starting", "reading", "tool", "waiting", "responding")
LABELS = {
    "timeout_idle": "无进展超时", "timeout_limit": "达到总时限", "stopped": "人工停止",
    "protocol": "协议解析失败", "launch": "启动失败", "auth": "认证失败",
    "permission": "权限受限", "model_mismatch": "模型不符", "evidence": "缺少交付证据",
    "review_blocked": "审核受阻", "integration": "写回受阻",
    "execution": "执行异常", "unknown": "原因未明",
}


def failure_code(timeout, code, reason):
    """Prefer observed controls, then structured errors, then known legacy labels."""
    cause = (timeout or {}).get("reason")
    if cause in ("idle", "limit", "stopped"):
        return "stopped" if cause == "stopped" else "timeout_" + cause
    if isinstance(code, str) and code in LABELS:
        return code
    legacy = {"执行器重复或冲突的终态": "protocol", "操作被拒绝": "permission",
              "未完成指定文件读取": "evidence", "未完成指定工具调用": "evidence",
              "没有收到回答": "evidence", "未收到最终结果": "protocol"}
    return legacy.get(reason, "unknown")
