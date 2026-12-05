import uuid

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from app.core.errors import BadRequest, NotFound
from app.db.query import like, paginate
from app.modules.audit import service as audit
from app.modules.capability.models import ToolDefinition, ToolPermission
from app.modules.capability.schemas import ToolOption, ToolOut, ToolUpdate
from app.modules.execution import visibility
from app.modules.execution.models import ToolCall
from app.modules.execution.schemas import ToolCallBrief
from app.modules.mcp.models import McpServer
from app.modules.organization import public as organization
from app.modules.permission.context import AccessContext


def usable_by(team_id: uuid.UUID) -> ColumnElement[bool]:
    """工具对某个团队可用的唯一判断条件：绑定、发布和运行时都用它。"""
    granted = select(ToolPermission.tool_id).where(ToolPermission.team_id == team_id)
    return (
        ToolDefinition.enabled
        & ToolDefinition.available
        & (ToolDefinition.permission_policy != "deny")
        & (McpServer.status == "enabled")
        & or_(ToolDefinition.scope == "global", ToolDefinition.id.in_(granted))
    )


async def to_out(db: AsyncSession, rows: list[ToolDefinition]) -> list[ToolOut]:
    servers = {
        s.id: s for s in await db.scalars(select(McpServer).where(McpServer.id.in_({r.server_id for r in rows})))
    }
    teams: dict[uuid.UUID, list[uuid.UUID]] = {r.id: [] for r in rows}
    stmt = select(ToolPermission.tool_id, ToolPermission.team_id).where(ToolPermission.tool_id.in_(teams))
    for tool_id, team_id in await db.execute(stmt):
        teams[tool_id].append(team_id)
    return [
        ToolOut.model_validate(r).model_copy(
            update={
                "server_code": servers[r.server_id].code,
                "server_name": servers[r.server_id].name,
                "team_ids": teams[r.id],
            }
        )
        for r in rows
    ]


async def list_tools(
    db: AsyncSession, page: int, size: int, keyword: str, server_id: uuid.UUID | None, enabled: bool | None
):
    stmt = select(ToolDefinition).order_by(ToolDefinition.server_id, ToolDefinition.tool_name)
    if keyword:
        stmt = stmt.where(
            ToolDefinition.tool_name.ilike(like(keyword)) | ToolDefinition.description.ilike(like(keyword))
        )
    if server_id:
        stmt = stmt.where(ToolDefinition.server_id == server_id)
    if enabled is not None:
        stmt = stmt.where(ToolDefinition.enabled == enabled)
    rows, total = await paginate(db, stmt, page, size)
    return await to_out(db, rows), total


async def update_tool(db: AsyncSession, ctx: AccessContext, tool_id: uuid.UUID, data: ToolUpdate) -> ToolOut:
    t = await db.get(ToolDefinition, tool_id)
    if not t:
        raise NotFound("工具不存在")
    changes = data.model_dump(exclude_unset=True)
    team_ids = changes.pop("team_ids", None)
    for k, v in changes.items():
        if v is not None:
            setattr(t, k, v)
    if team_ids is not None:
        wanted = set(team_ids)
        await organization.require_teams_exist(db, wanted)
        await db.execute(delete(ToolPermission).where(ToolPermission.tool_id == tool_id))
        db.add_all([ToolPermission(tool_id=tool_id, team_id=i, created_by=ctx.user_id) for i in wanted])
    t.updated_by = ctx.user_id
    audit.record(
        db, ctx, "tool.update", "tool", tool_id, changes=changes, teams=[str(i) for i in team_ids or []] or None
    )
    await db.commit()
    return (await to_out(db, [t]))[0]


async def options_for_team(db: AsyncSession, team_id: uuid.UUID) -> list[ToolOption]:
    stmt = (
        select(ToolDefinition, McpServer.name)
        .join(McpServer, McpServer.id == ToolDefinition.server_id)
        .where(usable_by(team_id))
        .order_by(McpServer.name, ToolDefinition.tool_name)
    )
    return [
        ToolOption(
            id=t.id,
            server_name=name,
            tool_name=t.tool_name,
            description=t.description,
            permission_policy=t.permission_policy,
        )
        for t, name in await db.execute(stmt)
    ]


async def unusable(db: AsyncSession, team_id: uuid.UUID, tool_ids: set[uuid.UUID]) -> set[uuid.UUID]:
    """哪些工具这个团队现在不能用。顺便给能用的加共享锁：删除 MCP 服务要等这次绑定或发布做完。"""
    if not tool_ids:
        return set()
    stmt = (
        select(ToolDefinition.id)
        .join(McpServer, McpServer.id == ToolDefinition.server_id)
        .where(ToolDefinition.id.in_(tool_ids), usable_by(team_id))
        .with_for_update(read=True)
    )
    return tool_ids - set(await db.scalars(stmt))


async def names(db: AsyncSession, tool_ids: set[uuid.UUID], *, lock: bool = False) -> dict[uuid.UUID, str]:
    """lock：给查到的工具加共享锁，删除、同步要等当前事务做完。"""
    stmt = select(ToolDefinition.id, ToolDefinition.tool_name).where(ToolDefinition.id.in_(tool_ids))
    if lock:
        stmt = stmt.with_for_update(read=True)
    return dict((await db.execute(stmt)).all())


async def ensure_usable(db: AsyncSession, team_id: uuid.UUID, tool_ids: set[uuid.UUID]) -> None:
    bad = await unusable(db, team_id, tool_ids)
    if bad:
        raise BadRequest("包含未启用或未授权给该团队的工具", details={"tool_ids": [str(i) for i in bad]})


async def list_calls(db: AsyncSession, tool_id: uuid.UUID, page: int, size: int) -> tuple[list[ToolCallBrief], int]:
    stmt = select(ToolCall).where(ToolCall.tool_id == tool_id).order_by(ToolCall.created_at.desc())
    rows, total = await paginate(db, stmt, page, size)
    return [visibility.tool_call_brief(t) for t in rows], total


async def overview(
    db: AsyncSession, owner_team: uuid.UUID, visible_teams: set[uuid.UUID] | None, include: set[uuid.UUID]
) -> list[dict]:
    """Agent 工作台的工具选择器用。visible_teams 为 None 表示能看全部工具（工具管理员）；否则只列这些团队里
    至少一个能用的工具，另外加上 include（Agent 已绑定的，要说明为什么不能用）。usable 按归属团队判断。只读。"""
    stmt = (
        select(ToolDefinition, McpServer)
        .join(McpServer, McpServer.id == ToolDefinition.server_id)
        .order_by(McpServer.name, ToolDefinition.tool_name)
    )
    if visible_teams is not None:
        stmt = stmt.where(or_(ToolDefinition.id.in_(include), *[usable_by(t) for t in visible_teams]))
    rows = (await db.execute(stmt)).all()
    ok_ids = set(
        await db.scalars(
            select(ToolDefinition.id)
            .join(McpServer, McpServer.id == ToolDefinition.server_id)
            .where(ToolDefinition.id.in_([t.id for t, _ in rows]), usable_by(owner_team))
        )
    )
    out = []
    for t, server in rows:
        if t.id in ok_ids:
            reason = None
        elif server.status != "enabled":
            reason = "MCP 服务已停用"
        elif not t.enabled:
            reason = "工具没启用"
        elif not t.available:
            reason = "MCP 服务里已经没有这个工具"
        elif t.permission_policy == "deny":
            reason = "工具被设为禁止使用"
        else:
            reason = "没授权给归属团队，请工具管理员授权"
        out.append(
            {"id": str(t.id), "server_name": server.name, "tool_name": t.tool_name, "description": t.description,
             "permission_policy": t.permission_policy, "usable": reason is None, "reason": reason}
        )  # fmt: skip
    return out
