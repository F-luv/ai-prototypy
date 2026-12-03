"""JSON 结构化日志，并在输出前抹掉密钥。"""

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

from app.core.context import trace_id_var

_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\$argon2[^\s'\",)]+"),
    re.compile(r"gAAAAA[A-Za-z0-9_\-=]{20,}"),  # 加密后的凭证
    re.compile(r"(?i)((?:authorization|cookie)[\"']?\s*[:=]\s*[\"']?)[^\"'\r\n}]+"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9_\-.=]{8,}"),
    re.compile(
        r"(?i)((?:api[_-]?key|passwd|password|token|secret|authorization)[\\\"']*\s*[:=]\s*[\\\"']*)[^\s\"',}\\]{4,}"
    ),
    re.compile(r"((?:密码|口令)\s*[:：=]\s*)[^\s，。,;；]{4,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"),  # JWT
    re.compile(r"(://[^:/@\s]+:)[^@/\s]+(?=@)"),
]


def redact(text: str) -> str:
    for p in _PATTERNS:
        text = p.sub(lambda m: (m.group(1) if m.lastindex else "") + "***", text)
    return text


_SENSITIVE = ("password", "passwd", "secret", "token", "apikey", "authorization", "cookie", "credential", "ciphertext")


def _is_sensitive(key: Any) -> bool:
    k = str(key).lower().replace("_", "").replace("-", "")
    return any(word in k for word in _SENSITIVE)


def mask(value: Any) -> Any:
    """遮住敏感字段，包括嵌套的对象和数组；普通文字里夹带的密钥也遮住。"""
    if isinstance(value, dict):
        return {k: ("***" if _is_sensitive(k) else mask(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask(v) for v in value]
    return redact(value) if isinstance(value, str) else value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
            "trace_id": trace_id_var.get(),
        }
        extra = getattr(record, "fields", None)
        if extra:
            out.update({k: redact(v) if isinstance(v, str) else v for k, v in extra.items()})
        if record.exc_info:
            out["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(out, ensure_ascii=False, default=str)


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    for name in ("httpx", "httpx2", "httpcore", "httpcore2", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)
