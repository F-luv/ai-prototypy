"""agent 对其他模块开放的只读接口。"""

import uuid

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.agent.models import AgentModelBinding, AgentVersion


async def uses_route(db: AsyncSession, route_id: uuid.UUID) -> bool:
    bound = exists().where(AgentModelBinding.model_route_id == route_id)
    released = exists().where(AgentVersion.model_route_id == route_id)
    return bool(await db.scalar(select(or_(bound, released))))
