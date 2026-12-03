import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Conflict, NotFound
from app.db.query import like, paginate
from app.modules.agent.models import (
    AgentDefinition,
    AgentGrant,
    AgentModelBinding,
    AgentToolBinding,
    AgentVersion,
)
from app.modules.agent.schemas import AgentConfig, AgentIn, AgentOut
from app.modules.audit import service as audit
from app.modules.capability import service as capability
from app.modules.capability.models import ToolDefinition
from app.modules.mcp.models import McpServer
from app.modules.model import service as models
from app.modules.organization import public as organization
from app.modules.permission.context import AccessContext
from app.modules.skill import service as skills
from app.modules.skill.models import AgentSkillBinding, SkillDefinition

_BINDINGS = ("model_route_id", "tool_ids", "skill_ids", "grant_team_ids")


def check_runtime(runtime_type: str, provider_type: str) -> None:
    """Claude Runtime 只跑 Claude；其他模型走 Generic Runtime。"""
    if (runtime_type == "claude") != (provider_type == "anthropic"):
        raise BadRequest("运行时与模型不匹配：Claude 模型用 Claude Runtime，其他模型用 Generic Runtime")


async def _ids(db: AsyncSession, col, where) -> list[uuid.UUID]:
    return list(await db.scalars(select(col).where(where)))


async def to_out(db: AsyncSession, a: AgentDefinition) -> AgentOut:
    v = await db.get(AgentVersion, a.current_version_id) if a.current_version_id else None
    names = await organization.team_names(db, [a.team_id])
    return AgentOut.model_validate(a).model_copy(
        update={
            "team_name": names.get(a.team_id, ""),
            "current_version_no": v.version_no if v else None,
            "model_route_id": await db.scalar(
                select(AgentModelBinding.model_route_id).where(AgentModelBinding.agent_id == a.id)
            ),
            "tool_ids": await _ids(db, AgentToolBinding.tool_id, AgentToolBinding.agent_id == a.id),
            "skill_ids": await _ids(db, AgentSkillBinding.skill_id, AgentSkillBinding.agent_id == a.id),
            "grant_team_ids": await _ids(db, AgentGrant.team_id, AgentGrant.agent_id == a.id),
        }
    )


async def get_managed(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> AgentDefinition:
    """只有管理员或归属团队里的 Agent 开发者能管理。"""
    ctx.require("agent:manage")
    a = await db.get(AgentDefinition, agent_id)
    if not a or a.status == "deleted":
        raise NotFound("Agent 不存在")
    ctx.require_team(a.team_id)
    return a


async def list_managed(db: AsyncSession, ctx: AccessContext, page: int, size: int, keyword: str, status: str):
    stmt = select(AgentDefinition).where(AgentDefinition.status != "deleted")
    if not ctx.is_admin:
        stmt = stmt.where(AgentDefinition.team_id.in_(ctx.team_ids))
    if keyword:
        stmt = stmt.where(AgentDefinition.name.ilike(like(keyword)) | AgentDefinition.code.ilike(like(keyword)))
    if status:
        stmt = stmt.where(AgentDefinition.status == status)
    rows, total = await paginate(db, stmt.order_by(AgentDefinition.updated_at.desc()), page, size)
    return [await to_out(db, r) for r in rows], total


async def _save_bindings(db: AsyncSession, ctx: AccessContext, a: AgentDefinition, data: AgentConfig) -> None:
    check_runtime(data.runtime_type, await models.provider_type_of(db, data.model_route_id))
    await capability.ensure_usable(db, a.team_id, set(data.tool_ids))
    await skills.ensure_usable(db, a.team_id, set(data.skill_ids))
    grants = set(data.grant_team_ids) - {a.team_id}
    current = set(await _ids(db, AgentGrant.team_id, AgentGrant.agent_id == a.id))
    # 只有管理员能分享给任意团队；开发者只能分享给自己所在的团队
    if not ctx.is_admin and (grants - current) - ctx.team_ids:
        raise BadRequest("只能把 Agent 授权给自己所在的团队")
    await organization.require_teams_exist(db, grants)
    for model in (AgentModelBinding, AgentToolBinding, AgentSkillBinding, AgentGrant):
        await db.execute(delete(model).where(model.agent_id == a.id))
    db.add(AgentModelBinding(agent_id=a.id, model_route_id=data.model_route_id))
    db.add_all([AgentToolBinding(agent_id=a.id, tool_id=i) for i in set(data.tool_ids)])
    db.add_all([AgentSkillBinding(agent_id=a.id, skill_id=i) for i in set(data.skill_ids)])
    db.add_all([AgentGrant(agent_id=a.id, team_id=i) for i in grants])


async def create(db: AsyncSession, ctx: AccessContext, data: AgentIn) -> AgentOut:
    ctx.require("agent:manage")
    ctx.require_team(data.team_id)
    await organization.require_active_team(db, data.team_id)
    if await db.scalar(select(AgentDefinition.id).where(AgentDefinition.code == data.code)):
        raise Conflict("Agent 编码已存在")
    a = AgentDefinition(**data.model_dump(exclude=set(_BINDINGS)), created_by=ctx.user_id)
    db.add(a)
    await db.flush()
    await _save_bindings(db, ctx, a, data)
    audit.record(db, ctx, "agent.create", "agent", a.id, code=a.code)
    await db.commit()
    return await to_out(db, a)


async def update(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, data: AgentConfig) -> AgentOut:
    """只改草稿。已发布的版本不受影响，要重新发布才生效。"""
    a = await get_managed(db, ctx, agent_id)
    for k, v in data.model_dump(exclude=set(_BINDINGS)).items():
        setattr(a, k, v)
    a.updated_by = ctx.user_id
    await _save_bindings(db, ctx, a, data)
    audit.record(db, ctx, "agent.update", "agent", a.id)
    await db.commit()
    return await to_out(db, a)


async def delete_agent(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> None:
    a = await get_managed(db, ctx, agent_id)
    if a.current_version_id:
        raise Conflict("已发布过的 Agent 不能删除，只能停用")
    # 草稿可能有测试记录，所以标记删除，并让出编码
    a.status, a.code = "deleted", f"del-{a.id.hex}"
    audit.record(db, ctx, "agent.delete", "agent", agent_id)
    await db.commit()


async def snapshot(db: AsyncSession, ctx: AccessContext, a: AgentDefinition, kind: str, note: str = "") -> AgentVersion:
    """把草稿固化成不可变版本。发布和测试都走这里，规则一致。"""
    route_id = await db.scalar(select(AgentModelBinding.model_route_id).where(AgentModelBinding.agent_id == a.id))
    if not route_id:
        raise BadRequest("请先绑定模型")
    check_runtime(a.runtime_type, await models.provider_type_of(db, route_id))
    await models.resolve_route(db, route_id)
    tool_ids = set(await _ids(db, AgentToolBinding.tool_id, AgentToolBinding.agent_id == a.id))
    await capability.ensure_usable(db, a.team_id, tool_ids)
    tool_rows = await db.execute(
        select(ToolDefinition, McpServer.code)
        .join(McpServer, McpServer.id == ToolDefinition.server_id)
        .where(ToolDefinition.id.in_(tool_ids))
        .order_by(McpServer.code, ToolDefinition.tool_name)
    )
    tools = [
        {
            "tool_id": str(t.id),
            "server_code": code,
            "tool_name": t.tool_name,
            "description": t.description,
            "input_schema": t.input_schema,
        }
        for t, code in tool_rows
    ]
    skill_ids = set(await _ids(db, AgentSkillBinding.skill_id, AgentSkillBinding.agent_id == a.id))
    await skills.ensure_usable(db, a.team_id, skill_ids)
    skill_list = []
    for sid in sorted(skill_ids):
        s, v = await db.get(SkillDefinition, sid), await skills.latest_version(db, sid)
        skill_list.append(
            {"skill_id": str(sid), "name": s.name, "version_no": v.version_no, "instructions": v.instructions}
        )
    number = 0
    if kind == "published":
        # 锁住定义行，避免两个人同时发布出相同的版本号
        await db.execute(select(AgentDefinition.id).where(AgentDefinition.id == a.id).with_for_update())
        last = await db.scalar(
            select(func.max(AgentVersion.version_no)).where(
                AgentVersion.agent_id == a.id, AgentVersion.kind == "published"
            )
        )
        number = (last or 0) + 1
    version = AgentVersion(
        agent_id=a.id,
        kind=kind,
        version_no=number,
        runtime_type=a.runtime_type,
        model_route_id=route_id,
        system_prompt=a.system_prompt,
        max_turns=a.max_turns,
        permission_policy=a.permission_policy,
        tools=tools,
        skills=skill_list,
        release_note=note,
        created_by=ctx.user_id,
    )
    db.add(version)
    await db.flush()
    return version


async def publish(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, note: str) -> AgentVersion:
    a = await get_managed(db, ctx, agent_id)
    v = await snapshot(db, ctx, a, "published", note)
    a.current_version_id, a.status, a.updated_by = v.id, "published", ctx.user_id
    audit.record(db, ctx, "agent.publish", "agent", a.id, version=v.version_no)
    await db.commit()
    return v


async def set_enabled(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, enabled: bool) -> AgentOut:
    a = await get_managed(db, ctx, agent_id)
    if not a.current_version_id:
        raise BadRequest("Agent 尚未发布")
    a.status, a.updated_by = "published" if enabled else "disabled", ctx.user_id
    audit.record(db, ctx, "agent.enable" if enabled else "agent.disable", "agent", a.id)
    await db.commit()
    return await to_out(db, a)


async def list_versions(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> list[AgentVersion]:
    await get_managed(db, ctx, agent_id)
    stmt = (
        select(AgentVersion)
        .where(AgentVersion.agent_id == agent_id, AgentVersion.kind == "published")
        .order_by(AgentVersion.version_no.desc())
    )
    return list(await db.scalars(stmt))
