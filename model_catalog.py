import json, os, re, subprocess
from pathlib import Path

_SAFE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_EXPORT_RE = re.compile(r"""^\s*export\s+ANTHROPIC_DEFAULT_(?:OPUS|SONNET|HAIKU)_MODEL=(['"]?)([A-Za-z0-9][A-Za-z0-9._-]{0,79})\1(?:\s*(?:#.*)?)?$""")
_ALIAS_RE = re.compile(r"""^\s*alias\s+cc-[A-Za-z0-9._-]+=(['"])(.+?)\1(?:\s*(?:#.*)?)?$""")
_MODEL_FLAG_RE = re.compile(r"""\bclaude\b.*?\s--model(?:=|\s+)(['"]?)([A-Za-z0-9][A-Za-z0-9._-]{0,79})\1(?:\s|$)""")
_ALIAS_MODEL_RE = re.compile(r"^(?:auto|(?:qwen|deepseek|glm)[A-Za-z0-9._-]*)$", re.I)


def _dedup(items):
    seen, out = set(), []
    for s in items:
        if isinstance(s, str) and _SAFE_RE.match(s) and ".." not in s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _discover_agy():
    try:
        res = subprocess.run(["agy", "models"], capture_output=True, text=True, timeout=25, check=False)
    except FileNotFoundError:
        return [], "未找到 agy 命令"
    except subprocess.TimeoutExpired:
        return [], "agy models 超时"
    except OSError:
        return [], "执行 agy 失败"
    if res.returncode != 0:
        return [], "agy models 执行失败"
    cols = [p[0] for line in (res.stdout or "").splitlines() if (p := line.split())]
    return _dedup(s for s in cols if s.startswith("gemini-") and "orchestrator" not in s.lower()), None


def _discover_codex():
    home = os.environ.get("CODEX_HOME", "").strip()
    path = (Path(home).expanduser() if home else Path.home() / ".codex") / "models_cache.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], "", "未找到 Codex 缓存"
    except (OSError, UnicodeDecodeError):
        return [], "", "读取 Codex 缓存失败"
    except ValueError:
        return [], "", "Codex 缓存格式无效"
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        return [], "", "Codex 缓存结构无效"
    codex_at = data["fetched_at"].strip() if isinstance(data.get("fetched_at"), str) else ""
    slugs = [m.get("slug") for m in data["models"] if isinstance(m, dict) and m.get("visibility") == "list" and isinstance(m.get("slug"), str) and m["slug"].startswith("gpt-")]
    return _dedup(slugs), codex_at, None


def _discover_claude():
    try:
        text = (Path.home() / ".zsh" / "conf.d" / "claude.zsh").read_text(encoding="utf-8")
    except FileNotFoundError:
        return [], "未找到 Claude 配置"
    except (OSError, UnicodeDecodeError):
        return [], "读取 Claude 配置失败"
    models = []
    for line in text.splitlines():
        if m := _EXPORT_RE.match(line):
            models.append(m.group(2))
        elif (am := _ALIAS_RE.match(line)) and (mm := _MODEL_FLAG_RE.search(am.group(2))):
            if _ALIAS_MODEL_RE.match(mm.group(2)):
                models.append(mm.group(2))
    return _dedup(m for m in models if _ALIAS_MODEL_RE.fullmatch(m)
                  and not re.search("image|audio|video|tts|asr|realtime",m,re.I)), None


def discover():
    agy, agy_err = _discover_agy()
    codex, codex_at, codex_err = _discover_codex()
    claude, claude_err = _discover_claude()
    errors = {k: v for k, v in (("agy", agy_err), ("codex", codex_err), ("claude", claude_err)) if v}
    return {"agy": agy, "codex": codex, "claude": claude, "errors": errors, "codexAt": codex_at}
