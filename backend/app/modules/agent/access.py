"""谁能使用哪个 Agent。"""

import uuid

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Concealed
from app.modules.agent.models import AgentDefinition, AgentGrant, AgentVersion, AgentVersionModel
from app.modules.agent.schemas import UsableAgent
from app.modules.permission.context import AccessContext


async def teams_allowed(db: AsyncSession, agent: AgentDefinition) -> set[uuid.UUID]:
    stmt = select(AgentGrant.team_id).where(AgentGrant.agent_id == agent.id)
    return {agent.team_id, *(await db.scalars(stmt))}


def granted(agent_id, team_id) -> ColumnElement[bool]:
    """团队现在有没有这个 Agent 的授权：是所属团队，或被授权的团队。"""
    return or_(
        select(AgentDefinition.id).where(AgentDefinition.id == agent_id, AgentDefinition.team_id == team_id).exists(),
        select(AgentGrant.id).where(AgentGrant.agent_id == agent_id, AgentGrant.team_id == team_id).exists(),
    )


async def require_usable(
    db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, team_id: uuid.UUID
) -> AgentDefinition:
    """用户必须是该团队成员，且该团队获得了授权，且 Agent 已启用。不满足一律当作不存在。"""
    ctx.require("agent:use")
    a = await db.get(AgentDefinition, agent_id)
    if not a or a.status != "enabled" or team_id not in ctx.team_roles or team_id not in await teams_allowed(db, a):
        raise Concealed("Agent 不存在或无权使用")
    return a


async def list_usable(db: AsyncSession, ctx: AccessContext) -> list[UsableAgent]:
    ctx.require("agent:use")
    mine = ctx.team_ids
    granted = select(AgentGrant.agent_id).where(AgentGrant.team_id.in_(mine))
    stmt = (
        select(AgentDefinition, AgentVersion)
        .join(AgentVersion, AgentVersion.id == AgentDefinition.current_version_id)
        .where(
            AgentDefinition.status == "enabled",
            or_(AgentDefinition.team_id.in_(mine), AgentDefinition.id.in_(granted)),
        )
        .order_by(AgentDefinition.name)
    )
    rows = (await db.execute(stmt)).all()
    # 用户看到的是线上版本锁定的模型，不是路由现在指向的
    pins = {m.version_id: m for m in await db.scalars(
        select(AgentVersionModel).where(AgentVersionModel.version_id.in_([v.id for _, v in rows]))
    )}  # fmt: skip
    return [
        UsableAgent(
            id=a.id,
            name=a.name,
            description=a.description,
            runtime_type=v.runtime_type,
            version_no=v.version_no,
            model_name=pins[v.id].config.get("deployment_name", "") if v.id in pins else "",
            tool_names=[t["tool_name"] for t in v.tools],
            team_ids=sorted(mine & await teams_allowed(db, a)),
            variables=list(v.variables or []),
            opening=v.opening or "",
        )
        for a, v in rows
    ]
