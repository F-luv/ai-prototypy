"""执行状态机。所有状态变化都用“旧状态匹配才更新”的方式，避免互相覆盖。"""

import uuid
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.execution.models import Execution

PENDING, QUEUED, RUNNING = "PENDING", "QUEUED", "RUNNING"
WAITING_APPROVAL = "WAITING_APPROVAL"
COMPLETED, FAILED, CANCELLED = "COMPLETED", "FAILED", "CANCELLED"
ACTIVE = {PENDING, QUEUED, RUNNING, WAITING_APPROVAL}
TERMINAL = {COMPLETED, FAILED, CANCELLED}

TRANSITIONS: dict[str, set[str]] = {
    PENDING: {QUEUED, CANCELLED, FAILED},
    QUEUED: {RUNNING, CANCELLED, FAILED},
    RUNNING: {WAITING_APPROVAL, COMPLETED, FAILED, CANCELLED},
    WAITING_APPROVAL: {RUNNING, FAILED, CANCELLED},
}


async def transition(
    db: AsyncSession,
    execution_id: uuid.UUID,
    to: str,
    *,
    frm: set[str],
    worker_id: str | None = None,
    **values: Any,
) -> bool:
    """返回是否真的更新了。worker_id 不为空时，只有仍持有这个任务的 Worker 才能更新。"""
    for f in frm:
        if to not in TRANSITIONS.get(f, set()):
            raise ValueError(f"不允许的状态变化 {f} -> {to}")
    stmt = update(Execution).where(Execution.id == execution_id, Execution.status.in_(frm))
    if worker_id:
        stmt = stmt.where(Execution.worker_id == worker_id)
    result = await db.execute(stmt.values(status=to, **values))
    return result.rowcount == 1  # type: ignore[attr-defined]
