import uuid

from fastapi import APIRouter

from app.adapters.mcp.launchers import load_launchers
from app.api.deps import Ctx, Db, PageNo, PageSize, require
from app.core.response import ApiResponse, Page, ok
from app.modules.mcp import service
from app.modules.mcp.schemas import CheckResult, LauncherOut, ServerIn, ServerOut, ServerUpdate, SyncResult

router = APIRouter(prefix="/mcp-servers", tags=["MCP 服务"], dependencies=[require("mcp:manage")])


@router.get("/launchers", response_model=ApiResponse[list[LauncherOut]])
async def launchers():
    """只返回名字和说明，不返回命令行。"""
    return ok([LauncherOut(key=x.key, description=x.description) for x in load_launchers().values()])


@router.get("", response_model=ApiResponse[Page[ServerOut]])
async def list_servers(db: Db, page: PageNo = 1, size: PageSize = 20, keyword: str = "", status: str = ""):
    items, total = await service.list_servers(db, page, size, keyword, status)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.post("", response_model=ApiResponse[ServerOut])
async def create_server(data: ServerIn, ctx: Ctx, db: Db):
    return ok(await service.create_server(db, ctx, data))


@router.patch("/{server_id}", response_model=ApiResponse[ServerOut])
async def update_server(server_id: uuid.UUID, data: ServerUpdate, ctx: Ctx, db: Db):
    return ok(await service.update_server(db, ctx, server_id, data))


@router.delete("/{server_id}", response_model=ApiResponse[None])
async def delete_server(server_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.delete_server(db, ctx, server_id)
    return ok()


@router.post("/{server_id}/test", response_model=ApiResponse[CheckResult])
async def test_server(server_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.check_server(db, ctx, server_id))


@router.post("/{server_id}/sync", response_model=ApiResponse[SyncResult])
async def sync_server(server_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.sync_tools(db, ctx, server_id))
