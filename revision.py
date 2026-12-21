"""Fingerprint the exact, explicitly authorized UTF-8 files."""
import hashlib
import json
import re
from pathlib import Path


MAX_BYTES = 100 * 1024


def snapshot(root, names):
    files = {}
    remaining = MAX_BYTES
    seen = set()
    root = root.resolve(strict=True)
    if not names:
        raise ValueError("请明确授权文件")
    for name in names:
        if not isinstance(name, str) or not name or "\\" in name or "\0" in name:
            raise ValueError("路径无效")
        rel = Path(name)
        path = root / rel
        if (rel.is_absolute() or str(rel)!=name or name in files or
                any(p.startswith(".") or p.lower() in {"credentials", "secrets"} for p in rel.parts) or
                any(s in rel.name.lower() for s in ("secret","credential","id_rsa","id_ed25519","token.","password", "private_key", "api_key", "id_ecdsa", "id_dsa", "apikey", "passwd")) or
                any(s.lower() in {".key", ".pem", ".pfx", ".p12", ".der", ".env", ".jks", ".ppk", ".kdbx"} for s in rel.suffixes) or
                path.resolve()!=path or not path.is_file() or path.stat().st_nlink!=1):
            raise ValueError("需要授权的普通项目文本文件")
        stat = path.stat()
        identity = (stat.st_dev, stat.st_ino)
        if identity in seen:
            raise ValueError("文件重复")
        seen.add(identity)
        with path.open("rb") as f:
            data = f.read(remaining+1)
        remaining -= len(data)
        if remaining < 0 or b"\0" in data:
            raise ValueError("只允许合计 100 KiB 内的文本文件")
        try:
            files[name] = data.decode()
        except UnicodeDecodeError as exc:
            raise ValueError("需要 UTF-8 文本文件") from exc
        if re.search(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", files[name]):
            raise ValueError("禁止密钥文件")
    return files


def digest(files):
    return hashlib.sha256(json.dumps(files,sort_keys=True,separators=(",",":")).encode()).hexdigest()
