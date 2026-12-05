import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Concealed, Conflict, NotFound
from app.db.query import like, paginate
from app.modules.agent import checks, public, versions
from app.modules.agent.models import (
    AgentDefinition,
    AgentGrant,
    AgentModelBinding,
    AgentToolBinding,
    AgentVersion,
)
from app.modules.agent.schemas import AgentConfig, AgentIn, AgentOut, VersionOut
from app.modules.audit import service as audit
from app.modules.capability import service as capability
from app.modules.capability.models import ToolDefinition
from app.modules.mcp.models import McpServer
from app.modules.model import public as models
from app.modules.organization import public as organization
from app.modules.permission.context import AccessContext
from app.modules.skill import service as skills
from app.modules.skill.models import AgentSkillBinding, SkillDefinition

_BINDINGS = ("model_route_id", "tool_ids", "skill_ids", "grant_team_ids")


def check_runtime(runtime_type: str, model: models.ModelInfo) -> None:
    """模型能在哪个 Runtime 里跑，由模型中心决定。"""
    if runtime_type != model.runtime_type:
        raise BadRequest("运行时与模型不匹配：Claude 模型用 Claude Runtime，其他模型用 Generic Runtime")


async def _ids(db: AsyncSession, col, where) -> list[uuid.UUID]:
    return list(await db.scalars(select(col).where(where)))


async def to_out(db: AsyncSession, a: AgentDefinition) -> AgentOut:
    v = await db.get(AgentVersion, a.current_version_id) if a.current_version_id else None
    names = await organization.team_names(db, [a.team_id])
    draft = await versions.draft_view(db, a)
    return AgentOut.model_validate(a).model_copy(
        update={
            "team_name": names.get(a.team_id, ""),
            "current_version_no": v.version_no if v else None,
            # 按有效配置比：路由换了模型、草稿文字没变，也算有未发布的修改
            "has_unpublished_changes": v is None or bool(versions.compare(await versions.version_view(db, v), draft)),
            "model_changed": v is not None and await versions.model_changed(db, v.id),
            "model_route_id": await db.scalar(
                select(AgentModelBinding.model_route_id).where(AgentModelBinding.agent_id == a.id)
            ),
            "tool_ids": await _ids(db, AgentToolBinding.tool_id, AgentToolBinding.agent_id == a.id),
            "skill_ids": await _ids(db, AgentSkillBinding.skill_id, AgentSkillBinding.agent_id == a.id),
            "grant_team_ids": await _ids(db, AgentGrant.team_id, AgentGrant.agent_id == a.id),
        }
    )


_HIDDEN = "Agent 不存在"


async def get_managed(
    db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, *, lock: bool = False
) -> AgentDefinition:
    """只有管理员或归属团队里的 Agent 开发者能管理。没权限和不存在的回答完全一样，不暴露存在与否。

    lock：要改状态、生成版本时锁住这一行，并重新读一遍。同一个 Agent 的发布、启用、归档、删除、保存
    排队进行，检查和修改不会交错。先查权限再加锁，没权限的人锁不住别人的数据。"""
    ctx.require("agent:manage")
    a = await db.get(AgentDefinition, agent_id)
    if not a or a.status == "deleted":
        raise NotFound(_HIDDEN)
    if not public.manages(ctx, a.team_id):
        raise Concealed(_HIDDEN)
    if lock:
        await db.execute(select(AgentDefinition.id).where(AgentDefinition.id == a.id).with_for_update())
        await db.refresh(a)
        if a.status == "deleted":
            raise NotFound(_HIDDEN)
    return a


def require_revision(a: AgentDefinition, expected: int) -> None:
    """保存、发布、恢复都要带上看到的 revision。对不上说明别人改过或发布过，不能覆盖。"""
    if a.revision != expected:
        raise Conflict("草稿已经被别人改过或发布过，请刷新后再操作", code="AGENT_EDIT_CONFLICT",
                       details={"revision": a.revision})  # fmt: skip


def require_editable(a: AgentDefinition) -> None:
    """归档后只能看，不能编辑、发布、调试、启用，要先取消归档。"""
    if a.status == "archived":
        raise Conflict("Agent 已归档，只能查看。要修改请先取消归档", code="AGENT_ARCHIVED")


async def list_managed(db: AsyncSession, ctx: AccessContext, page: int, size: int, keyword: str, status: str):
    # 已归档的默认不显示，按状态筛选时才显示
    hidden = ("deleted",) if status == "archived" else ("deleted", "archived")
    stmt = select(AgentDefinition).where(AgentDefinition.status.not_in(hidden))
    if not ctx.is_admin:
        stmt = stmt.where(AgentDefinition.team_id.in_(ctx.team_ids))
    if keyword:
        stmt = stmt.where(AgentDefinition.name.ilike(like(keyword)) | AgentDefinition.code.ilike(like(keyword)))
    if status:
        stmt = stmt.where(AgentDefinition.status == status)
    rows, total = await paginate(db, stmt.order_by(AgentDefinition.updated_at.desc()), page, size)
    return [await to_out(db, r) for r in rows], total


async def _lock_routes(db: AsyncSession, a: AgentDefinition, route_id: uuid.UUID) -> None:
    """锁住草稿要绑的路由，和线上版本还跟着的路由。换路由、改模型授权要等这次保存做完，反过来也一样。"""
    routes = {route_id}
    if a.current_version_id:
        routes.add(await db.scalar(select(AgentVersion.model_route_id).where(AgentVersion.id == a.current_version_id)))
    for r in sorted(routes):  # 固定顺序加锁，避免互相等待
        await models.lock_route(db, r)


async def _save_bindings(db: AsyncSession, ctx: AccessContext, a: AgentDefinition, data: AgentConfig) -> None:
    await _lock_routes(db, a, data.model_route_id)
    check_runtime(data.runtime_type, await models.info_of_route(db, data.model_route_id))
    grants = set(data.grant_team_ids) - {a.team_id}
    current = set(await _ids(db, AgentGrant.team_id, AgentGrant.agent_id == a.id))
    # 只有管理员能分享给任意团队；开发者只能分享给自己所在的团队
    if not ctx.is_admin and (grants - current) - ctx.team_ids:
        raise BadRequest("只能把 Agent 授权给自己所在的团队")
    await organization.require_teams_exist(db, grants)
    # 归属团队和共享团队都要有模型授权，管理员也一样：真正用模型的是这些团队。不会自动补授权
    info = await models.info_of_route(db, data.model_route_id)
    if missing := await models.missing_grants(db, info.deployment_id, grants | {a.team_id}):
        who = await checks.team_list(db, ctx, missing)
        raise BadRequest(
            f"这些团队没有这个模型的授权：{who}。请先在模型中心授权，或者不共享给它们",
            code="MODEL_NOT_GRANTED",
        )
    await capability.ensure_usable(db, a.team_id, set(data.tool_ids))
    await skills.ensure_usable(db, a.team_id, set(data.skill_ids))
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


def _changes(before: AgentOut, data: AgentConfig) -> tuple[list[str], dict]:
    """改了哪些字段，只记名字，不记内容（提示词可能有敏感信息）。共享团队记增减的团队编号。"""
    fields = []
    for k, v in data.model_dump().items():
        old = getattr(before, k)
        same = set(old) == set(v) if isinstance(v, list) else old == v
        if not same:
            fields.append(k)
    old, new = set(before.grant_team_ids) - {before.team_id}, set(data.grant_team_ids) - {before.team_id}
    grants = {"grants_added": sorted(map(str, new - old)), "grants_removed": sorted(map(str, old - new))}
    return sorted(fields), {k: v for k, v in grants.items() if v}


async def update(
    db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, data: AgentConfig, expected_revision: int
) -> AgentOut:
    """只改草稿。已发布的版本不受影响，要重新发布才生效。"""
    a = await get_managed(db, ctx, agent_id, lock=True)
    require_editable(a)
    require_revision(a, expected_revision)
    fields, grants = _changes(await to_out(db, a), data)
    for k, v in data.model_dump(exclude=set(_BINDINGS)).items():
        setattr(a, k, v)
    a.updated_by, a.revision = ctx.user_id, a.revision + 1
    await _save_bindings(db, ctx, a, data)
    audit.record(db, ctx, "agent.update", "agent", a.id, fields=fields, **grants)
    await db.commit()
    return await to_out(db, a)


async def delete_agent(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> None:
    a = await get_managed(db, ctx, agent_id, lock=True)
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
    # 锁住路由、模型、供应商，再记下路由现在指向的模型和行为指纹。以后运行只认这个，不再看路由
    await models.lock_route(db, route_id)
    check_runtime(a.runtime_type, await models.resolve_route(db, route_id, a.team_id))
    pin = await models.pin_route(db, route_id)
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
    versions.record_pin(db, version, pin)
    await db.flush()
    return version


async def publish(
    db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, note: str, expected_revision: int
) -> AgentVersion:
    """发布不改启停：第一次发布后是停用的，要手动启用；之后启用的还启用，停用的还停用。

    Agent 正在启用时，新版本发布后马上给用户用，所以除了发布条件，还要满足启用条件（比如必须有 API Key）。
    锁住这条 Agent：检查、分配版本号、生成版本、改线上版本指针在同一个事务里，和启用、归档、删除排队。
    检查不通过就整个回滚：不生成版本，不动线上版本指针，不改启停，也不改草稿。"""
    a = await get_managed(db, ctx, agent_id, lock=True)
    require_editable(a)
    # 两个人同时发布同一份草稿：后一个的 revision 对不上，只有一个成功
    require_revision(a, expected_revision)
    if a.current_version_id:
        current = await db.get(AgentVersion, a.current_version_id)
        if not versions.compare(await versions.version_view(db, current), await versions.draft_view(db, a)):
            raise Conflict("草稿和线上版本一样，没有要发布的修改", code="NOTHING_TO_PUBLISH")
    live = a.status == "enabled"
    report = await checks.check_draft(db, ctx, a, need_key=live)
    report.raise_if_failed("发布（这个 Agent 正在启用，新版本会马上生效，所以也要满足启用条件）" if live else "发布")
    v = await snapshot(db, ctx, a, "published", note)
    first = a.status == "draft"
    a.current_version_id, a.updated_by, a.revision = v.id, ctx.user_id, a.revision + 1
    if first:
        a.status = "disabled"
    audit.record(db, ctx, "agent.publish", "agent", a.id, version=v.version_no, **({"first": True} if first else {}))
    await db.commit()
    return v


async def set_enabled(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, enabled: bool) -> AgentOut:
    # 加锁：正在发布时要等它结束，再检查新的线上版本
    a = await get_managed(db, ctx, agent_id, lock=True)
    require_editable(a)
    if not a.current_version_id:
        raise BadRequest("Agent 尚未发布")
    if enabled:
        # 查的是线上版本，不是草稿：草稿有问题不影响启用
        (await checks.check_current(db, ctx, a)).raise_if_failed("启用")
    a.status, a.updated_by = "enabled" if enabled else "disabled", ctx.user_id
    audit.record(db, ctx, "agent.enable" if enabled else "agent.disable", "agent", a.id)
    await db.commit()
    return await to_out(db, a)


async def check(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> dict:
    """不改任何东西，只看草稿能不能发布、线上版本能不能启用。"""
    a = await get_managed(db, ctx, agent_id)
    current = await checks.check_current(db, ctx, a)
    # 草稿按“现在发布”的标准查：启用中的 Agent 发布新版本，也要满足启用条件
    draft = await checks.check_draft(db, ctx, a, need_key=a.status == "enabled")
    return {"draft": draft.out(), "current": current.out() if current else None}


async def archive(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> AgentOut:
    """归档：不能用、不能改，默认不在列表里。版本、会话和执行记录都保留，编码也不让出。"""
    a = await get_managed(db, ctx, agent_id, lock=True)
    require_editable(a)
    if not a.current_version_id:
        raise Conflict("没发布过的草稿不用归档，可以直接删除")
    a.status, a.archived_at, a.archived_by, a.updated_by = "archived", datetime.now(UTC), ctx.user_id, ctx.user_id
    audit.record(db, ctx, "agent.archive", "agent", a.id)
    await db.commit()
    return await to_out(db, a)


async def unarchive(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> AgentOut:
    """取消归档后是停用的，要再手动启用；启用时会重新检查。"""
    a = await get_managed(db, ctx, agent_id, lock=True)
    if a.status != "archived":
        raise Conflict("这个 Agent 没有归档")
    a.status, a.archived_at, a.archived_by, a.updated_by = "disabled", None, None, ctx.user_id
    audit.record(db, ctx, "agent.unarchive", "agent", a.id)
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


# ---- 版本详情、比较、恢复 ----


async def version_out(db: AsyncSession, ctx: AccessContext, v: AgentVersion) -> VersionOut:
    return VersionOut.model_validate(v).model_copy(update={"model": await versions.model_out(db, ctx, v.id)})


async def list_versions_out(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> list[VersionOut]:
    return [await version_out(db, ctx, v) for v in await list_versions(db, ctx, agent_id)]


async def _version(db: AsyncSession, a: AgentDefinition, version_id: uuid.UUID) -> AgentVersion:
    v = await db.get(AgentVersion, version_id)
    if not v or v.agent_id != a.id or v.kind != "published":
        raise NotFound("版本不存在")
    return v


async def version_detail(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, version_id: uuid.UUID):
    a = await get_managed(db, ctx, agent_id)
    return await version_out(db, ctx, await _version(db, a, version_id))


async def diff(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, base: str, target: str) -> dict:
    """比较两个版本，或者草稿和某个版本。base、target 取 draft、current 或版本编号。"""
    a = await get_managed(db, ctx, agent_id)
    (base_name, old), (target_name, new) = await versions.view_of(db, a, base), await versions.view_of(db, a, target)
    return {"base": base_name, "target": target_name, "changes": versions.compare(old, new)}


async def restore_preview(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, version_id: uuid.UUID) -> dict:
    a = await get_managed(db, ctx, agent_id)
    require_editable(a)
    return await versions.restore_plan(db, ctx, a, await _version(db, a, version_id))


async def restore(
    db: AsyncSession,
    ctx: AccessContext,
    agent_id: uuid.UUID,
    version_id: uuid.UUID,
    expected_revision: int,
    digest: str,
) -> AgentOut:
    """把旧版本的内容恢复成新草稿。线上版本、启停、版本号都不动；恢复后要重新通过检查才能发布。

    预览之后有变化（草稿被改、依赖变了）就拒绝，要重新预览。已删除的依赖在预览里列出，确认后跳过并记审计。"""
    a = await get_managed(db, ctx, agent_id, lock=True)
    require_editable(a)
    require_revision(a, expected_revision)
    v = await _version(db, a, version_id)
    plan = await versions.restore_plan(db, ctx, a, v)
    if plan["blocked"]:
        # 原路由查不到：不保留草稿现在的模型冒充恢复成功，也不选默认模型。什么都不改
        raise Conflict(plan["blocked"], code="RESTORE_ROUTE_MISSING")
    if plan["digest"] != digest:
        raise Conflict("预览之后情况有变化，请重新预览再恢复", code="RESTORE_PREVIEW_STALE")
    a.runtime_type, a.system_prompt = v.runtime_type, v.system_prompt
    a.max_turns, a.permission_policy = v.max_turns, v.permission_policy
    await db.execute(delete(AgentModelBinding).where(AgentModelBinding.agent_id == a.id))
    db.add(AgentModelBinding(agent_id=a.id, model_route_id=v.model_route_id))
    tools = {uuid.UUID(t["tool_id"]) for t in v.tools}
    alive_tools = set(await capability.names(db, tools))
    skill_ids = {uuid.UUID(x["skill_id"]) for x in v.skills}
    alive_skills = set(await db.scalars(select(SkillDefinition.id).where(SkillDefinition.id.in_(skill_ids))))
    for model in (AgentToolBinding, AgentSkillBinding):
        await db.execute(delete(model).where(model.agent_id == a.id))
    db.add_all([AgentToolBinding(agent_id=a.id, tool_id=i) for i in alive_tools])
    db.add_all([AgentSkillBinding(agent_id=a.id, skill_id=i) for i in alive_skills])
    a.updated_by, a.revision = ctx.user_id, a.revision + 1
    skipped = [f"{i['kind']}:{i['name']}" for i in plan["items"] if i["status"] == "missing"]
    audit.record(db, ctx, "agent.restore", "agent", a.id, version=v.version_no, skipped=skipped)
    await db.commit()
    return await to_out(db, a)
