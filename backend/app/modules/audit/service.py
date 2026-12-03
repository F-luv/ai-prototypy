import hashlib
import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import trace_id_var
from app.core.logging import mask
from app.db.query import like, paginate
from app.db.redis import get_redis
from app.db.session import get_sessionmaker
from app.modules.audit.models import AuditLog
from app.modules.permission.context import AccessContext

log = logging.getLogger("app.audit")


def record(
    db: AsyncSession,
    ctx: AccessContext | None,
    action: str,
    resource_type: str,
    resource_id: uuid.UUID | str | None = None,
    *,
    outcome: str = "success",
    username: str | None = None,
    ip: str | None = None,
    **detail: Any,
) -> None:
    """与业务操作写在同一个事务里：操作成功才有记录，记录失败操作也回滚。"""
    db.add(
        AuditLog(
            user_id=ctx.user_id if ctx else None,
            username=ctx.user.username if ctx else username,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            outcome=outcome,
            detail=mask(detail),
            ip=ctx.ip if ctx else ip,
            trace_id=trace_id_var.get(),
        )
    )


async def record_denied(ctx: AccessContext, method: str, path: str, reason: str) -> None:
    """越权被拒也要留痕。同一个人 60 秒内重复同一个请求只记一次。记录失败不影响正常返回。"""
    try:
        key = "denied:" + hashlib.sha256(f"{ctx.user_id}|{method}|{path}".encode()).hexdigest()
        if not await get_redis().set(key, "1", ex=60, nx=True):
            return
        async with get_sessionmaker()() as db:
            record(db, ctx, "access.denied", "api", outcome="failure", method=method, path=path[:300], reason=reason)
            await db.commit()
    except Exception:
        log.exception("failed to record denied access")


async def list_logs(db: AsyncSession, page: int, size: int, keyword: str, outcome: str) -> tuple[list[AuditLog], int]:
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc())
    if keyword:
        k = like(keyword)
        stmt = stmt.where(AuditLog.action.ilike(k) | AuditLog.username.ilike(k))
    if outcome:
        stmt = stmt.where(AuditLog.outcome == outcome)
    return await paginate(db, stmt, page, size)
