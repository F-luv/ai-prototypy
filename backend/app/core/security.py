"""密码哈希和登录会话。会话令牌存 Redis，登出即失效；Redis 里只存令牌的哈希。"""

import asyncio
import hashlib
import secrets
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.config import get_settings
from app.core.errors import BadRequest
from app.db.redis import get_redis

SESSION_COOKIE = "aap_session"
_hasher = PasswordHasher()
_DUMMY = _hasher.hash(secrets.token_hex(16))


def validate_password(password: str) -> None:
    if len(password) < 10 or password.isdigit() or password.isalpha():
        raise BadRequest("密码至少 10 位，且要同时包含字母和数字或符号")


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(password: str, hashed: str | None) -> bool:
    """hashed 为空时也做一次哈希，避免用响应时间猜账号是否存在。"""

    def _run() -> bool:
        try:
            return _hasher.verify(hashed or _DUMMY, password) and hashed is not None
        except (VerifyMismatchError, InvalidHashError):
            return False

    return await asyncio.to_thread(_run)


def _key(token: str) -> str:
    return "session:" + hashlib.sha256(token.encode()).hexdigest()


def credential_tag(password_hash: str) -> str:
    """密码指纹。会话里记着它，密码一改，所有旧会话自动失效，不依赖 Redis 删除成功。"""
    return hashlib.sha256(password_hash.encode()).hexdigest()[:32]


async def create_session(user_id: uuid.UUID, tag: str) -> str:
    token = secrets.token_urlsafe(32)
    r, ttl = get_redis(), get_settings().session_ttl_seconds
    await r.set(_key(token), f"{user_id}:{tag}", ex=ttl)
    await r.sadd(f"user_sessions:{user_id}", _key(token))
    await r.expire(f"user_sessions:{user_id}", ttl)
    return token


async def resolve_session(token: str) -> tuple[uuid.UUID, str] | None:
    value = await get_redis().get(_key(token))
    user_id, _, tag = (value or "").partition(":")
    # 升级前的会话没有指纹，要求重新登录
    return (uuid.UUID(user_id), tag) if tag else None


async def destroy_session(token: str) -> None:
    await get_redis().delete(_key(token))


async def destroy_all_sessions(user_id: uuid.UUID) -> None:
    r = get_redis()
    keys = await r.smembers(f"user_sessions:{user_id}")
    await r.delete(f"user_sessions:{user_id}", *keys)
