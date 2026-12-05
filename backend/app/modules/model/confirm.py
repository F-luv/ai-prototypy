"""改模型配置前的确认凭证。

凭证由服务器签名，10 分钟内有效，绑定：操作类型、操作人、目标、具体改动的摘要、改之前的状态（各行的 revision，
只增不减，所以 A 改成 B 再改回 A，旧凭证也失效）、完整影响范围的摘要。
签名只防篡改，不加密，所以里面只放编号和摘要，不放配置、密钥或 Agent 名字。
签名密钥从加密密钥派生，派生时带上用途标签，和别的用途的密钥互不相同。
"""

import base64
import hashlib
import hmac
import json
import time
from functools import lru_cache
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import get_settings
from app.core.errors import Conflict

TTL_SECONDS = 600
_PURPOSE = b"aap/model-change-confirm/v1"


@lru_cache
def _key() -> bytes:
    raw = get_settings().encryption_keys.get_secret_value().split(",")[0].strip().encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_PURPOSE).derive(raw)


def digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def issue(claims: dict[str, Any], now: float | None = None) -> str:
    body = dict(claims, exp=int((now or time.time()) + TTL_SECONDS))
    payload = _b64(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_key(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def verify(token: str, claims: dict[str, Any], now: float | None = None) -> None:
    """凭证对不上任何一项（被改过、过期、换人、改的内容或影响范围变了、中间又有人改过）都拒绝。"""
    stale = Conflict("确认已经过期，或者确认后又有变化。请重新查看影响范围再确认", code="MODEL_CHANGE_CONFIRM_STALE")
    try:
        payload, sig = token.split(".")
        good = _b64(hmac.new(_key(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            raise stale
        body = json.loads(_unb64(payload))
    except (ValueError, TypeError):
        raise stale from None
    if body.pop("exp", 0) < (now or time.time()) or body != claims:
        raise stale
