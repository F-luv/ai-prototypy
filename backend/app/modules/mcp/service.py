import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.mcp.launchers import get_launcher
from app.adapters.mcp.session import McpSession, McpTarget, McpTool
from app.core.crypto import get_cipher, mask_secret
from app.core.egress import check_mcp_url
from app.core.errors import AppError, BadRequest, Conflict, NotFound, UpstreamError
from app.db.query import like, paginate
from app.modules.agent import public as agents
from app.modules.audit import service as audit
from app.modules.capability.models import ToolDefinition
from app.modules.mcp.models import McpServer
from app.modules.mcp.schemas import CheckResult, ServerIn, ServerOut, ServerUpdate, SyncResult
from app.modules.permission.context import AccessContext


async def get_server(db: AsyncSession, server_id: uuid.UUID) -> McpServer:
    s = await db.get(McpServer, server_id)
    if not s:
        raise NotFound("MCP 服务不存在")
    return s


async def to_out(db: AsyncSession, rows: list[McpServer]) -> list[ServerOut]:
    stmt = (
        select(ToolDefinition.server_id, func.count())
        .where(ToolDefinition.server_id.in_([r.id for r in rows]))
        .group_by(ToolDefinition.server_id)
    )
    counts = dict((await db.execute(stmt)).all())
    return [ServerOut.model_validate(r).model_copy(update={"tool_count": counts.get(r.id, 0)}) for r in rows]


async def list_servers(db: AsyncSession, page: int, size: int, keyword: str, status: str):
    stmt = select(McpServer).order_by(McpServer.created_at.desc())
    if keyword:
        stmt = stmt.where(McpServer.name.ilike(like(keyword)) | McpServer.code.ilike(like(keyword)))
    if status:
        stmt = stmt.where(McpServer.status == status)
    rows, total = await paginate(db, stmt, page, size)
    return await to_out(db, rows), total


def _check_endpoint(transport: str, url: str | None, launcher_key: str | None) -> None:
    if transport == "stdio":
        if url or not launcher_key:
            raise BadRequest("STDIO 服务只能选择启动项")
        get_launcher(launcher_key)
    else:
        if launcher_key or not url:
            raise BadRequest("HTTP 服务必须填写地址")
        check_mcp_url(url)


def _set_auth(s: McpServer, auth_type: str, header: str | None, secret: str | None) -> None:
    if auth_type == "none":
        s.auth_type, s.auth_header, s.auth_ciphertext, s.auth_masked = "none", None, None, None
        return
    if s.transport == "stdio":
        raise BadRequest("STDIO 服务不使用请求头认证")
    if auth_type == "header" and not header:
        raise BadRequest("请填写认证请求头名称")
    if not secret and not (s.auth_ciphertext and s.auth_type == auth_type):
        raise BadRequest("请填写认证密钥")
    s.auth_type, s.auth_header = auth_type, header if auth_type == "header" else None
    if secret:
        s.auth_ciphertext, s.auth_masked = get_cipher().encrypt(secret), mask_secret(secret)


async def create_server(db: AsyncSession, ctx: AccessContext, data: ServerIn) -> ServerOut:
    if await db.scalar(select(McpServer.id).where(McpServer.code == data.code)):
        raise Conflict("服务编码已存在")
    _check_endpoint(data.transport, data.url, data.launcher_key)
    s = McpServer(
        **data.model_dump(exclude={"auth_type", "auth_header", "auth_secret"}), created_by=ctx.user_id, auth_type="none"
    )
    _set_auth(s, data.auth_type, data.auth_header, data.auth_secret)
    db.add(s)
    await db.flush()
    audit.record(db, ctx, "mcp_server.create", "mcp_server", s.id, code=s.code, transport=s.transport)
    await db.commit()
    return (await to_out(db, [s]))[0]


async def update_server(db: AsyncSession, ctx: AccessContext, server_id: uuid.UUID, data: ServerUpdate) -> ServerOut:
    s = await get_server(db, server_id)
    changes = data.model_dump(exclude_unset=True, exclude={"auth_type", "auth_header", "auth_secret"})
    url, key = changes.get("url") or s.url, changes.get("launcher_key") or s.launcher_key
    _check_endpoint(s.transport, url, key)
    if url != s.url and s.auth_ciphertext and not data.auth_secret and data.auth_type != "none":
        raise BadRequest("修改地址时必须重新填写认证密钥")
    for k, v in changes.items():
        if v is not None:
            setattr(s, k, v)
    if data.auth_type or data.auth_secret:
        _set_auth(s, data.auth_type or s.auth_type, data.auth_header or s.auth_header, data.auth_secret)
    s.updated_by = ctx.user_id
    audit.record(db, ctx, "mcp_server.update", "mcp_server", s.id, fields=sorted(data.model_fields_set))
    await db.commit()
    return (await to_out(db, [s]))[0]


async def delete_server(db: AsyncSession, ctx: AccessContext, server_id: uuid.UUID) -> None:
    # 先锁服务和它的工具：正在绑定或发布这些工具的 Agent 做完以后才检查，之后也不会有人新绑上
    s = await db.scalar(select(McpServer).where(McpServer.id == server_id).with_for_update())
    if not s:
        raise NotFound("MCP 服务不存在")
    tools = set(await db.scalars(select(ToolDefinition.id).where(ToolDefinition.server_id == s.id).with_for_update()))
    if users := await agents.users_of(db, tool_ids=tools):
        raise agents.in_use(ctx, users, f"MCP 服务 {s.name} 的工具")
    await agents.forget_deleted(db, tool_ids=tools)
    await db.delete(s)
    audit.record(db, ctx, "mcp_server.delete", "mcp_server", server_id, code=s.code)
    await db.commit()


def target_of(s: McpServer) -> McpTarget:
    headers = None
    if s.auth_ciphertext:
        secret = get_cipher().decrypt(s.auth_ciphertext)
        headers = (
            {"Authorization": f"Bearer {secret}"} if s.auth_type == "bearer" else {s.auth_header or "X-Api-Key": secret}
        )
    return McpTarget(s.transport, s.url, s.launcher_key, headers)


async def _discover(db: AsyncSession, s: McpServer) -> list[McpTool]:
    s.last_checked_at = datetime.now(UTC)
    try:
        async with McpSession(target_of(s)) as session:
            tools = await session.list_tools()
        s.health, s.health_message = "healthy", None
        return tools
    except AppError as e:
        s.health, s.health_message = "unhealthy", e.message
        raise


async def check_server(db: AsyncSession, ctx: AccessContext, server_id: uuid.UUID) -> CheckResult:
    s = await get_server(db, server_id)
    try:
        tools = await _discover(db, s)
        result = CheckResult(ok=True, message="连接成功", tool_count=len(tools))
    except AppError as e:
        result = CheckResult(ok=False, message=e.message)
    audit.record(db, ctx, "mcp_server.test", "mcp_server", s.id, outcome="success" if result.ok else "failure")
    await db.commit()
    return result


async def sync_tools(db: AsyncSession, ctx: AccessContext, server_id: uuid.UUID) -> SyncResult:
    s = await get_server(db, server_id)
    if s.status != "enabled":
        raise BadRequest("服务已停用")
    try:
        found = await _discover(db, s)
    except AppError as e:
        await db.commit()
        raise UpstreamError(e.message) from e
    existing = {
        t.tool_name: t for t in await db.scalars(select(ToolDefinition).where(ToolDefinition.server_id == s.id))
    }
    added = updated = 0
    for f in found:
        t = existing.pop(f.name, None)
        if t is None:
            db.add(
                ToolDefinition(
                    server_id=s.id,
                    tool_name=f.name,
                    description=f.description,
                    input_schema=f.input_schema,
                    output_schema=f.output_schema,
                    created_by=ctx.user_id,
                )
            )
            added += 1
            continue
        if t.input_schema != f.input_schema or t.description != f.description:
            # 工具定义变了就自动停用，管理员要重新确认，防止工具被悄悄替换
            t.description, t.input_schema, t.enabled = f.description, f.input_schema, False
            updated += 1
        t.output_schema, t.available = f.output_schema, True
    for t in existing.values():
        t.available = False
    audit.record(db, ctx, "mcp_server.sync", "mcp_server", s.id, added=added, updated=updated, missing=len(existing))
    await db.commit()
    return SyncResult(added=added, updated=updated, missing=len(existing))
