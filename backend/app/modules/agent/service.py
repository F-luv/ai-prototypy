import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Concealed, Conflict, NotFound
from app.db.query import like, paginate
from app.modules.agent import checks, public, variables, versions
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
from app.modules.skill.models import AgentSkillBinding, SkillDefinition, SkillVersion

_BINDINGS = ("model_route_id", "tool_ids", "skill_ids", "grant_team_ids")
# 2.3.3 新增的配置。接口不传表示保持现在的设置
_EXTRA = ("model_params", "variables", "opening")
# 调试版本复用：有效配置摘要的算法版本。改了摘要覆盖的内容就要加 1，旧摘要不再匹配，不会被误复用
HASH_VERSION = 1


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


def _fields(data: AgentConfig, a: AgentDefinition | None) -> dict:
    """草稿要写入的字段。新增的三项不传就保持现在的值；变量定义和提示词一起检查。"""
    out = data.model_dump(exclude=set(_BINDINGS) | set(_EXTRA))
    if data.model_params is not None:
        out["model_params"] = models.params.normalize(data.model_params)
    else:
        out["model_params"] = dict(a.model_params) if a else {}
    if data.variables is not None:
        out["variables"] = variables.normalize(data.variables)
    else:
        out["variables"] = list(a.variables) if a else []
    out["opening"] = data.opening if data.opening is not None else (a.opening if a else "")
    variables.check_definitions(out["variables"], out["system_prompt"])
    return out


async def check_params(db: AsyncSession, route_id: uuid.UUID, params: dict) -> None:
    """Agent 级参数必须是路由现在指向的模型能接受的。不支持就拒绝，不悄悄忽略。"""
    errors, _ = models.params.problems(await models.route_param_support(db, route_id), params)
    if errors:
        raise BadRequest(errors[0][1], code=errors[0][0])


async def _save_bindings(db: AsyncSession, ctx: AccessContext, a: AgentDefinition, data: AgentConfig) -> None:
    await _lock_routes(db, a, data.model_route_id)
    check_runtime(data.runtime_type, await models.info_of_route(db, data.model_route_id))
    await check_params(db, data.model_route_id, a.model_params)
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
    a = AgentDefinition(**_fields(data, None), created_by=ctx.user_id)
    db.add(a)
    await db.flush()
    await _save_bindings(db, ctx, a, data)
    audit.record(db, ctx, "agent.create", "agent", a.id, code=a.code)
    await db.commit()
    return await to_out(db, a)


def _changes(before: AgentOut, data: AgentConfig, new: dict) -> tuple[list[str], dict]:
    """改了哪些字段，只记名字，不记内容（提示词、变量可能有敏感信息）。共享团队记增减的团队编号。"""
    fields = []
    for k, v in (data.model_dump(exclude=set(_EXTRA)) | {k: new[k] for k in _EXTRA}).items():
        old = getattr(before, k)
        same = set(old) == set(v) if isinstance(v, list) and k != "variables" else old == v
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
    new = _fields(data, a)
    fields, grants = _changes(await to_out(db, a), data, new)
    for k, v in new.items():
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


async def _content(db: AsyncSession, a: AgentDefinition) -> tuple[dict, models.Pin]:
    """草稿现在的有效配置，按版本的样子整理好；同时锁定路由现在指向的模型。发布和调试都走这里，规则一致。"""
    route_id = await db.scalar(select(AgentModelBinding.model_route_id).where(AgentModelBinding.agent_id == a.id))
    if not route_id:
        raise BadRequest("请先绑定模型")
    # 锁住路由、模型、供应商，再记下路由现在指向的模型和行为指纹。以后运行只认这个，不再看路由
    await models.lock_route(db, route_id)
    check_runtime(a.runtime_type, await models.resolve_route(db, route_id, a.team_id))
    await check_params(db, route_id, a.model_params)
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
    content = {
        "runtime_type": a.runtime_type,
        "model_route_id": route_id,
        "system_prompt": a.system_prompt,
        "max_turns": a.max_turns,
        "permission_policy": a.permission_policy,
        "tools": tools,
        "skills": skill_list,
        "model_params": dict(a.model_params),
        "variables": list(a.variables),
        "opening": a.opening,
    }
    return content, pin


# 调试版本摘要覆盖的有效配置：锁定的模型（编号、行为指纹、算法版本）、提示词、轮数、权限策略、
# 工具（编号、名字、说明、参数格式）、Skill（编号、名字、版本号、全文）、Agent 参数、变量定义、开场白。
# 路由编号不算（运行只认锁定的模型），模型和供应商的显示名不算（和 SC-203 的行为比较规则一致）
_HASHED = ("runtime_type", "system_prompt", "max_turns", "permission_policy", "tools", "skills",
           "model_params", "variables", "opening")  # fmt: skip


def config_hash(content: dict, pin: models.Pin) -> str:
    return versions.digest(
        {"hash_version": HASH_VERSION, "model": [str(pin.deployment_id), pin.fingerprint, pin.fp_version]}
        | {k: content[k] for k in _HASHED}
    )


async def _insert(
    db: AsyncSession, ctx: AccessContext, a: AgentDefinition, kind: str, note: str, content: dict, pin: models.Pin,
    config: str | None = None,
) -> AgentVersion:  # fmt: skip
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
        release_note=note,
        created_by=ctx.user_id,
        config_hash=config,
        hash_version=HASH_VERSION if config else None,
        source_revision=a.revision,
        **content,
    )
    db.add(version)
    await db.flush()
    versions.record_pin(db, version, pin)
    await db.flush()
    return version


async def snapshot(db: AsyncSession, ctx: AccessContext, a: AgentDefinition, kind: str, note: str = "") -> AgentVersion:
    """把草稿固化成不可变版本。"""
    content, pin = await _content(db, a)
    return await _insert(db, ctx, a, kind, note, content, pin)


async def test_version(db: AsyncSession, ctx: AccessContext, a: AgentDefinition) -> AgentVersion:
    """调试用的版本：草稿的有效配置和已有的调试版本完全一样就复用，否则新建。

    调用前已锁住 Agent 行、跑过完整的实时检查。同一份配置并发调试也只生成一个（行锁之外还有部分唯一索引兜底）。
    升级前的调试版本没有摘要，不补造、不复用、不删除。"""
    content, pin = await _content(db, a)
    h = config_hash(content, pin)
    found = await db.scalar(
        select(AgentVersion)
        .where(AgentVersion.agent_id == a.id, AgentVersion.kind == "test",
               AgentVersion.hash_version == HASH_VERSION, AgentVersion.config_hash == h)
        .limit(1)
    )  # fmt: skip
    if found is not None:
        return found
    return await _insert(db, ctx, a, "test", "", content, pin, h)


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
    a.model_params, a.variables, a.opening = dict(v.model_params), list(v.variables), v.opening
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


# ---- 复制 ----


async def copy(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, data) -> dict:
    """复制成新草稿（D-03、AR-306）。要能管理原 Agent 和目标团队。

    复制：运行时、模型路由、提示词、最大轮数、工具权限、Agent 参数、变量定义、开场白、工具和 Skill 的绑定。
    不复制：共享团队、会话、执行记录、版本（含调试版本）、启停状态。新草稿 revision 从 0 开始，不自动发布。
    原来的模型路由对目标团队不能用时拒绝，要用户明确选一个能用的，不自动换成默认模型。
    目标团队不能用的工具、Skill，用户确认后才去掉，并记审计。从历史版本复制时，列出和版本锁定内容不一样的地方。"""
    src = await get_managed(db, ctx, agent_id)
    if not public.manages(ctx, data.team_id):
        raise Concealed("团队不存在")
    await organization.require_active_team(db, data.team_id)
    notes: list[str] = []
    if data.source == "draft":
        cfg = {"runtime_type": src.runtime_type, "system_prompt": src.system_prompt, "max_turns": src.max_turns,
               "permission_policy": src.permission_policy, "model_params": dict(src.model_params),
               "variables": list(src.variables), "opening": src.opening}  # fmt: skip
        route = await db.scalar(select(AgentModelBinding.model_route_id).where(AgentModelBinding.agent_id == src.id))
        tools = set(await _ids(db, AgentToolBinding.tool_id, AgentToolBinding.agent_id == src.id))
        skill_ids = set(await _ids(db, AgentSkillBinding.skill_id, AgentSkillBinding.agent_id == src.id))
        label = "草稿"
    else:
        try:
            v = await _version(db, src, uuid.UUID(data.source))
        except ValueError:
            raise NotFound("版本不存在") from None
        cfg = {"runtime_type": v.runtime_type, "system_prompt": v.system_prompt, "max_turns": v.max_turns,
               "permission_policy": v.permission_policy, "model_params": dict(v.model_params),
               "variables": list(v.variables), "opening": v.opening}  # fmt: skip
        route = v.model_route_id
        tools = {uuid.UUID(t["tool_id"]) for t in v.tools}
        skill_ids = {uuid.UUID(s["skill_id"]) for s in v.skills}
        label = f"v{v.version_no}"
        # 新草稿会按路由现在指向的模型、Skill 的最新版本运行，和版本锁定的不一定一样
        pin = await versions.pin_of(db, v.id)
        try:
            now = await models.pin_route(db, route)
            if pin is None or pin.deployment_id != now.deployment_id:
                was = pin.config.get("deployment_name", "查不到的模型") if pin else "查不到的模型"
                notes.append(f"模型路由现在指向 {now.config['deployment_name']}，复制后用它；这个版本锁定的是 {was}")
            elif pin.fingerprint != now.fingerprint:
                notes.append("模型还是同一个，但配置在这个版本发布后改过，复制后用现在的配置")
        except NotFound:
            pass
        for s in v.skills:
            sid = uuid.UUID(s["skill_id"])
            latest = await db.scalar(select(func.max(SkillVersion.version_no)).where(SkillVersion.skill_id == sid))
            if latest is not None and latest != s["version_no"]:
                notes.append(f"Skill {s['name']} 这个版本用的是 v{s['version_no']}，复制后会用最新的 v{latest}")
    if data.model_route_id is not None:
        if data.model_route_id != route:
            notes.append("按你的选择换了模型")
        route = data.model_route_id
    route_problem = await _route_problem(db, route, cfg["runtime_type"], data.team_id, cfg["model_params"])
    bad_tools = await capability.unusable(db, data.team_id, tools)
    bad_skills = await skills.unusable(db, data.team_id, skill_ids)
    tool_names = await capability.names(db, bad_tools)
    skill_names = dict((await db.execute(select(SkillDefinition.id, SkillDefinition.name)
                                         .where(SkillDefinition.id.in_(bad_skills)))).all())  # fmt: skip
    unusable = {
        "tools": sorted(tool_names.get(i, "已删除的工具") for i in bad_tools),
        "skills": sorted(skill_names.get(i, "已删除的 Skill") for i in bad_skills),
    }
    code_taken = bool(await db.scalar(select(AgentDefinition.id).where(AgentDefinition.code == data.code)))
    suggested = await _free_code(db, data.code) if code_taken else data.code
    plan = {"source": label, "route_problem": route_problem, "unusable": unusable, "notes": notes,
            "code_taken": code_taken, "suggested_code": suggested}  # fmt: skip
    if data.dry_run:
        return plan
    if code_taken:
        raise Conflict(f"编码 {data.code} 已经被用了，可以用 {plan['suggested_code']}", code="AGENT_CODE_EXISTS",
                       details=plan)  # fmt: skip
    if route_problem:
        raise Conflict(f"{route_problem}。请选一个目标团队能用的模型", code="COPY_ROUTE_UNUSABLE", details=plan)
    if (bad_tools or bad_skills) and not data.drop_unusable:
        raise Conflict("有目标团队不能用的工具或 Skill，确认去掉后才能复制", code="COPY_RESOURCES_UNUSABLE",
                       details=plan)  # fmt: skip
    variables.check_definitions(cfg["variables"], cfg["system_prompt"])
    a = AgentDefinition(code=data.code, name=data.name, team_id=data.team_id, description=src.description,
                        created_by=ctx.user_id, **cfg)  # fmt: skip
    db.add(a)
    await db.flush()
    db.add(AgentModelBinding(agent_id=a.id, model_route_id=route))
    db.add_all([AgentToolBinding(agent_id=a.id, tool_id=i) for i in tools - bad_tools])
    db.add_all([AgentSkillBinding(agent_id=a.id, skill_id=i) for i in skill_ids - bad_skills])
    audit.record(db, ctx, "agent.copy", "agent", a.id, source=str(src.id), from_version=label,
                 dropped=unusable["tools"] + unusable["skills"])  # fmt: skip
    await db.commit()
    return plan | {"agent": (await to_out(db, a)).model_dump(mode="json")}


async def _route_problem(
    db: AsyncSession, route_id: uuid.UUID | None, runtime_type: str, team_id: uuid.UUID, params: dict
) -> str | None:
    """路由对目标团队能不能用。能用返回 None。会锁住路由、模型、供应商，和保存草稿一样。"""
    if route_id is None:
        return "原来没有绑定模型"
    try:
        await models.lock_route(db, route_id)
        info = await models.info_of_route(db, route_id)
    except NotFound:
        return "原来的模型路由已经不存在"
    if not info.enabled:
        return f"模型 {info.name} 已停用"
    if info.runtime_type != runtime_type:
        return f"模型 {info.name} 和运行时不匹配"
    if await models.missing_grants(db, info.deployment_id, {team_id}):
        return f"目标团队没有模型 {info.name} 的授权"
    errors, _ = models.params.problems(await models.route_param_support(db, route_id), params)
    if errors:
        return errors[0][1]
    return None


async def _free_code(db: AsyncSession, code: str) -> str:
    base = f"{code[:40]}-copy"
    for n in range(1, 100):
        candidate = base if n == 1 else f"{base}-{n}"
        if not await db.scalar(select(AgentDefinition.id).where(AgentDefinition.code == candidate)):
            return candidate
    return f"{base}-{uuid.uuid4().hex[:6]}"
