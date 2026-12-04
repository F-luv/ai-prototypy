from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Date, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.agent.models import AgentDefinition
from app.modules.execution.models import Execution, ModelCall, ToolCall
from app.modules.model import public as models

_INPUT = func.coalesce(func.sum(ModelCall.input_tokens + ModelCall.cache_read_tokens + ModelCall.cache_write_tokens), 0)
_OUTPUT = func.coalesce(func.sum(ModelCall.output_tokens), 0)


async def _by_model(db: AsyncSession, stmt) -> list[dict[str, Any]]:
    found = [dict(r) for r in (await db.execute(stmt)).mappings()]
    names = await models.names(db, {r["deployment_id"] for r in found})
    return [{"name": names[r.pop("deployment_id")], **r} for r in found]


async def usage(db: AsyncSession, days: int) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=days)
    day = cast(func.timezone(get_settings().timezone, ModelCall.created_at), Date).label("day")
    cols = (func.count().label("calls"), _INPUT.label("input_tokens"), _OUTPUT.label("output_tokens"))

    async def rows(stmt) -> list[dict[str, Any]]:
        return [dict(r) for r in (await db.execute(stmt)).mappings()]

    errors = func.coalesce(func.sum(case((ModelCall.status == "error", 1), else_=0)), 0).label("errors")
    return {
        "daily": await rows(select(day, *cols).where(ModelCall.created_at >= since).group_by(day).order_by(day)),
        "by_model": await _by_model(
            db,
            select(
                ModelCall.deployment_id,
                *cols,
                errors,
                cast(func.avg(ModelCall.duration_ms), type_=ModelCall.duration_ms.type).label("avg_duration_ms"),
            )
            .where(ModelCall.created_at >= since)
            .group_by(ModelCall.deployment_id)
            .order_by(_OUTPUT.desc()),
        ),
        "by_agent": await rows(
            select(AgentDefinition.name.label("name"), *cols)
            .join(Execution, Execution.id == ModelCall.execution_id)
            .join(AgentDefinition, AgentDefinition.id == Execution.agent_id)
            .where(ModelCall.created_at >= since)
            .group_by(AgentDefinition.name)
            .order_by(_OUTPUT.desc())
            .limit(10)
        ),
        "executions": await rows(
            select(Execution.status.label("status"), func.count().label("count"))
            .where(Execution.created_at >= since)
            .group_by(Execution.status)
        ),
        "tools": await rows(
            select(
                ToolCall.tool_name.label("name"),
                func.count().label("calls"),
                func.sum(case((ToolCall.status == "SUCCESS", 0), else_=1)).label("failures"),
            )
            # 没有服务名的是模型编的工具名，可能夹带内容
            .where(ToolCall.created_at >= since, ToolCall.server_code != "")
            .group_by(ToolCall.tool_name)
            .order_by(func.count().desc())
            .limit(10)
        ),
    }
