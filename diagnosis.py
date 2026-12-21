"""解析模型输出的诊断建议（仅标准库）。"""
import json
import re

_FENCE = re.compile(r"```[ \t]*(?:json)?[ \t]*\r?\n(.*)\r?\n```[ \t]*", re.I | re.S)
_FIELDS = {"routes", "reason"}


def _has_ctrl(text, keep_nl):
    for ch in text:
        code = ord(ch)
        if keep_nl and code in (9, 10, 13):
            continue
        if code < 32 or 127 <= code <= 159:
            return True
    return False


def _pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("重复键")
        obj[key] = value
    return obj


def parse_suggestion(text):
    if not isinstance(text, str):
        raise ValueError("类型错误")
    if _has_ctrl(text, True):
        raise ValueError("控制字符")
    body = text.strip()
    if not body:
        raise ValueError("内容为空")
    fence = _FENCE.fullmatch(body)
    if fence:
        body = fence.group(1)
    try:
        obj = json.loads(body, strict=False, object_pairs_hook=_pairs)
    except json.JSONDecodeError:
        raise ValueError("格式错误") from None
    if not isinstance(obj, dict):
        raise ValueError("类型错误")
    if set(obj) - _FIELDS:
        raise ValueError("未知字段")
    if "reason" not in obj:
        raise ValueError("缺少说明")
    reason = obj["reason"]
    if not isinstance(reason, str):
        raise ValueError("类型错误")
    if _has_ctrl(reason, True):
        raise ValueError("控制字符")
    reason = reason.strip()
    if not reason:
        raise ValueError("说明为空")
    if not any("一" <= ch <= "鿿" for ch in reason):
        raise ValueError("说明非中文")
    routes = obj.get("routes", {})
    if not isinstance(routes, dict):
        raise ValueError("类型错误")
    for key, value in routes.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("类型错误")
        if _has_ctrl(key, False) or _has_ctrl(value, False):
            raise ValueError("控制字符")
    return {"routes": dict(routes), "reason": reason}
