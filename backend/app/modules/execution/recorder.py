"""把运行过程写进数据库，并同步推给前端。实现 Runtime 的 EventSink。"""

import asyncio
import uuid
from typing import Any

from sqlalchemy import func, select, update

from app.db.session import get_sessionmaker
from app.modules.execution import stream
from app.modules.execution.models import Execution, ExecutionEvent, ModelCall
from app.modules.runtime.base import ModelCallInfo


class Recorder:
    def __init__(self, execution_id: uuid.UUID, deployment_id: uuid.UUID):
        self.execution_id = execution_id
        self._deployment_id = deployment_id
        self._lock = asyncio.Lock()
        self._seq: int | None = None
        self._thinking = False
        self.partial: list[str] = []

    async def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        async with self._lock, get_sessionmaker()() as db:
            if self._seq is None:
                stmt = select(func.max(ExecutionEvent.seq)).where(ExecutionEvent.execution_id == self.execution_id)
                self._seq = await db.scalar(stmt) or 0
            self._seq += 1
            db.add(
                ExecutionEvent(execution_id=self.execution_id, seq=self._seq, event_type=event_type, payload=payload)
            )
            await db.commit()
            await stream.publish(self.execution_id, event_type, payload)

    async def status(self, status: str, **extra: Any) -> None:
        await self.emit("status", {"status": status, **extra})

    # ---- EventSink ----

    async def text_delta(self, text: str) -> None:
        self._thinking = False
        self.partial.append(text)
        await stream.publish(self.execution_id, "text_delta", {"text": text})

    async def thinking(self) -> None:
        if not self._thinking:
            self._thinking = True
            await self.emit("step", {"label": "思考"})

    async def note(self, text: str) -> None:
        self.partial.clear()
        await self.emit("note", {"text": text})

    async def model_call(self, info: ModelCallInfo) -> None:
        self._thinking = False
        async with get_sessionmaker()() as db:
            db.add(
                ModelCall(
                    execution_id=self.execution_id,
                    deployment_id=self._deployment_id,
                    model_name=info.model_name,
                    status=info.status,
                    input_tokens=info.input_tokens,
                    output_tokens=info.output_tokens,
                    cache_read_tokens=info.cache_read_tokens,
                    cache_write_tokens=info.cache_write_tokens,
                    stop_reason=info.stop_reason,
                    duration_ms=info.duration_ms,
                    error_message=info.error_message,
                )
            )
            # 缓存读写的部分也算输入，这样总数才完整
            total_in = info.input_tokens + info.cache_read_tokens + info.cache_write_tokens
            await db.execute(
                update(Execution)
                .where(Execution.id == self.execution_id)
                .values(
                    input_tokens=Execution.input_tokens + total_in,
                    output_tokens=Execution.output_tokens + info.output_tokens,
                )
            )
            await db.commit()
        await self.emit(
            "model_call",
            {
                "model_name": info.model_name,
                "status": info.status,
                "input_tokens": total_in,
                "output_tokens": info.output_tokens,
            },
        )
