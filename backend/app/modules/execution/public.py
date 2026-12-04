"""execution 对其他模块开放的只读接口。"""

import uuid

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.execution.models import Execution


async def uses_model(db: AsyncSession, deployment_id: uuid.UUID) -> bool:
    return bool(await db.scalar(select(exists().where(Execution.model_id == deployment_id))))
