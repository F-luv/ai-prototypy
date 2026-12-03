import uuid

from fastapi import APIRouter

from app.api.deps import Ctx, Db, PageNo, PageSize, require
from app.core.response import ApiResponse, Page, ok
from app.modules.capability import service
from app.modules.capability.schemas import ToolOption, ToolOut, ToolUpdate
from app.modules.execution.schemas import ToolCallBrief

router = APIRouter(prefix="/tools", tags=["工具"])
Manage = require("mcp:manage")


@router.get("", response_model=ApiResponse[Page[ToolOut]], dependencies=[Manage])
async def list_tools(
    db: Db,
    page: PageNo = 1,
    size: PageSize = 20,
    keyword: str = "",
    server_id: uuid.UUID | None = None,
    enabled: bool | None = None,
):
    items, total = await service.list_tools(db, page, size, keyword, server_id, enabled)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.get("/options", response_model=ApiResponse[list[ToolOption]], dependencies=[require("agent:manage")])
async def options(team_id: uuid.UUID, ctx: Ctx, db: Db):
    ctx.require_team(team_id)
    return ok(await service.options_for_team(db, team_id))


@router.patch("/{tool_id}", response_model=ApiResponse[ToolOut], dependencies=[Manage])
async def update_tool(tool_id: uuid.UUID, data: ToolUpdate, ctx: Ctx, db: Db):
    return ok(await service.update_tool(db, ctx, tool_id, data))


@router.get(
    "/{tool_id}/calls", response_model=ApiResponse[Page[ToolCallBrief]], dependencies=[require("execution:view_all")]
)
async def tool_calls(tool_id: uuid.UUID, db: Db, page: PageNo = 1, size: PageSize = 20):
    items, total = await service.list_calls(db, tool_id, page, size)
    return ok(Page(items=items, total=total, page=page, size=size))
