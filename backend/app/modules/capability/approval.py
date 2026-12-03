"""人工确认接口。以后接入 OA 审批等，只需要换一个实现。"""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select, update

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.modules.execution import states
from app.modules.execution.models import ToolCall
from app.modules.execution.recorder import Recorder


@dataclass(frozen=True)
class ApprovalRequest:
    execution_id: uuid.UUID
    tool_call_id: uuid.UUID
    tool_name: str


class ApprovalProvider(Protocol):
    async def wait(self, req: ApprovalRequest) -> bool: ...


class UserApproval:
    """由发起对话的用户在网页上确认。超时按拒绝处理。"""

    def __init__(self, recorder: Recorder, worker_id: str):
        self._recorder, self._worker_id = recorder, worker_id
        self._lock = asyncio.Lock()

    async def wait(self, req: ApprovalRequest) -> bool:
        async with self._lock:  # 同一次执行里一个一个确认
            async with get_sessionmaker()() as db:
                await states.transition(
                    db,
                    req.execution_id,
                    states.WAITING_APPROVAL,
                    frm={states.RUNNING},
                    worker_id=self._worker_id,
                )
                await db.commit()
            await self._recorder.status(
                states.WAITING_APPROVAL, tool_call_id=str(req.tool_call_id), tool_name=req.tool_name
            )
            approved = await self._poll(req)
            async with get_sessionmaker()() as db:
                await states.transition(
                    db,
                    req.execution_id,
                    states.RUNNING,
                    frm={states.WAITING_APPROVAL},
                    worker_id=self._worker_id,
                )
                await db.commit()
            await self._recorder.status(states.RUNNING)
            return approved

    async def _poll(self, req: ApprovalRequest) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + get_settings().approval_timeout_seconds
        while loop.time() < deadline:
            async with get_sessionmaker()() as db:
                status = await db.scalar(select(ToolCall.status).where(ToolCall.id == req.tool_call_id))
            if status in ("APPROVED", "REJECTED"):
                return status == "APPROVED"
            await asyncio.sleep(0.5)
        # 超时的同时用户可能刚点了确认，以数据库为准
        async with get_sessionmaker()() as db:
            result = await db.execute(
                update(ToolCall)
                .where(ToolCall.id == req.tool_call_id, ToolCall.status == "PENDING_APPROVAL")
                .values(status="REJECTED", error_message="等待确认超时", approval_decided_at=datetime.now(UTC))
            )
            await db.commit()
            if result.rowcount:  # type: ignore[attr-defined]
                return False
            return await db.scalar(select(ToolCall.status).where(ToolCall.id == req.tool_call_id)) == "APPROVED"
