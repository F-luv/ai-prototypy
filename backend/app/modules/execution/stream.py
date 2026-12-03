"""执行事件的实时通道（Redis Stream）。持久事件另存数据库，文字增量只走这里。"""

import json
import uuid
from typing import Any

from app.core.config import get_settings
from app.db.redis import get_redis

WAKE_KEY = "executions:wake"


def key(execution_id: uuid.UUID) -> str:
    return f"execution:{execution_id}:events"


async def publish(execution_id: uuid.UUID, event_type: str, payload: dict[str, Any]) -> None:
    r = get_redis()
    async with r.pipeline(transaction=False) as p:
        p.xadd(
            key(execution_id),
            {"type": event_type, "data": json.dumps(payload, ensure_ascii=False)},
            maxlen=20_000,
            approximate=True,
        )
        p.expire(key(execution_id), get_settings().stream_ttl_seconds)
        await p.execute()


async def read(execution_id: uuid.UUID, last_id: str, block_ms: int) -> list[tuple[str, str, str]]:
    rows = await get_redis().xread({key(execution_id): last_id}, count=200, block=block_ms)
    return [(i, f["type"], f["data"]) for _, items in rows or [] for i, f in items]


async def wake_workers() -> None:
    await get_redis().lpush(WAKE_KEY, "1")
    await get_redis().ltrim(WAKE_KEY, 0, 99)


async def wait_for_wake(timeout_s: float) -> None:
    await get_redis().brpop([WAKE_KEY], timeout=timeout_s)
