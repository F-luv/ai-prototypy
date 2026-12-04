"""agent 对其他模块开放的只读接口。"""

import uuid
from dataclasses import dataclass

from sqlalchemy import bindparam, delete, exists, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY, TEXT
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.modules.agent.models import AgentDefinition, AgentGrant, AgentModelBinding, AgentToolBinding, AgentVersion
from app.modules.permission.context import AccessContext
from app.modules.skill.models import AgentSkillBinding


def manages(ctx: AccessContext, team_id: uuid.UUID) -> bool:
    """能不能管理（编辑、发布、调试、看配置和依赖）某个团队的 Agent：平台管理员，或者有开发权限、
    并且现在是这个团队的成员。角色是账号级的，团队成员身份决定它在哪些团队生效。只是被共享使用的团队不算。"""
    return ctx.is_admin or (ctx.has("agent:manage") and team_id in ctx.team_roles)


async def uses_route(db: AsyncSession, route_id: uuid.UUID) -> bool:
    bound = exists().where(AgentModelBinding.model_route_id == route_id)
    released = exists().where(AgentVersion.model_route_id == route_id)
    return bool(await db.scalar(select(or_(bound, released))))


async def teams_using_route(db: AsyncSession, route_id: uuid.UUID) -> set[uuid.UUID]:
    """换路由会影响哪些团队：草稿绑着它、或线上版本还跟着它走的 Agent（已删除的除外），
    它们的归属团队和共享团队。已归档、已停用的也算，因为以后还能恢复使用。"""
    drafts = select(AgentModelBinding.agent_id).where(AgentModelBinding.model_route_id == route_id)
    online = select(AgentVersion.id).where(AgentVersion.model_route_id == route_id)
    stmt = select(AgentDefinition.id, AgentDefinition.team_id).where(
        AgentDefinition.status != "deleted",
        or_(AgentDefinition.id.in_(drafts), AgentDefinition.current_version_id.in_(online)),
    )
    rows = (await db.execute(stmt)).all()
    shared = select(AgentGrant.team_id).where(AgentGrant.agent_id.in_([r.id for r in rows]))
    return {r.team_id for r in rows} | set(await db.scalars(shared))


@dataclass(frozen=True)
class AgentRef:
    id: uuid.UUID
    code: str
    name: str
    team_id: uuid.UUID


# 线上版本里的工具和 Skill 存在 JSON 里，没有外键，要这样查
_ONLINE = """
    SELECT a.id FROM agent_definition a JOIN agent_version v ON v.id = a.current_version_id
    WHERE a.status <> 'deleted' AND EXISTS (
        SELECT 1 FROM jsonb_array_elements(v.{column}) x WHERE x->>'{key}' = ANY(:ids))
"""


async def users_of(
    db: AsyncSession, *, tool_ids: set[uuid.UUID] = frozenset(), skill_ids: set[uuid.UUID] = frozenset()
) -> list[AgentRef]:
    """哪些 Agent 的草稿或线上版本用着这些工具或 Skill（已删除的除外）。只看历史版本的不算。"""
    ids: set[uuid.UUID] = set()
    for wanted, binding, col, column, key in (
        (tool_ids, AgentToolBinding, AgentToolBinding.tool_id, "tools", "tool_id"),
        (skill_ids, AgentSkillBinding, AgentSkillBinding.skill_id, "skills", "skill_id"),
    ):
        if not wanted:
            continue
        ids |= set(await db.scalars(select(binding.agent_id).where(col.in_(wanted))))
        online = text(_ONLINE.format(column=column, key=key)).bindparams(bindparam("ids", type_=ARRAY(TEXT)))
        ids |= set(await db.scalars(online, {"ids": [str(i) for i in wanted]}))
    stmt = (
        select(AgentDefinition)
        .where(AgentDefinition.id.in_(ids), AgentDefinition.status != "deleted")
        .order_by(AgentDefinition.name)
    )
    return [AgentRef(a.id, a.code, a.name, a.team_id) for a in await db.scalars(stmt)]


async def forget_deleted(
    db: AsyncSession, *, tool_ids: set[uuid.UUID] = frozenset(), skill_ids: set[uuid.UUID] = frozenset()
) -> None:
    """删资源前，去掉已删除草稿留下的绑定。这些草稿不会再回来，留着只会挡住删除。"""
    dead = select(AgentDefinition.id).where(AgentDefinition.status == "deleted")
    if tool_ids:
        await db.execute(
            delete(AgentToolBinding).where(AgentToolBinding.tool_id.in_(tool_ids), AgentToolBinding.agent_id.in_(dead))
        )
    if skill_ids:
        await db.execute(
            delete(AgentSkillBinding).where(
                AgentSkillBinding.skill_id.in_(skill_ids), AgentSkillBinding.agent_id.in_(dead)
            )
        )


def in_use(ctx: AccessContext, users: list[AgentRef], what: str) -> Conflict:
    """资源还在用时的错误。只说出调用者能管理的 Agent；其他的只说“还有别的”，不给名字、编号和数量。
    管理员看得到全部 Agent 的名字（只是名字，看不到会话内容）。"""
    visible = [u for u in users if manages(ctx, u.team_id)]
    others = len(visible) < len(users)
    how = "请先在这些 Agent 的草稿里去掉它，用在线上版本里的还要重新发布；或者只停用，不删除"
    if visible:
        names = "、".join(u.name for u in visible[:5]) + (" 等" if len(visible) > 5 else "")
        extra = "，还有你看不到的其他 Agent 在用" if others else ""
        message = f"{what}还在被这些 Agent 使用：{names}{extra}。{how}"
    else:
        message = f"{what}还在被 Agent 使用，不能删除。你看不到是哪些 Agent，请联系平台管理员处理；也可以只停用，不删除"
    return Conflict(
        message,
        code="RESOURCE_IN_USE",
        details={"agents": [{"id": str(u.id), "code": u.code, "name": u.name} for u in visible], "others": others},
    )
