import re
import uuid

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse

from app.api.deps import Ctx, Db, PageNo, PageSize, current_context
from app.core.errors import AppError, BadRequest
from app.core.response import ApiResponse, Page, ok
from app.db.session import get_sessionmaker
from app.modules.execution import service
from app.modules.execution.schemas import (
    ApprovalIn,
    CancelOut,
    EventOut,
    ExecutionDetail,
    ExecutionOut,
    ModelCallOut,
    ToolCallOut,
)

router = APIRouter(prefix="/executions", tags=["执行"])


@router.get("", response_model=ApiResponse[Page[ExecutionOut]])
async def list_executions(
    ctx: Ctx,
    db: Db,
    page: PageNo = 1,
    size: PageSize = 20,
    status: str = "",
    agent_id: uuid.UUID | None = None,
):
    items, total = await service.list_visible(db, ctx, page, size, status, agent_id)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.get("/{execution_id}", response_model=ApiResponse[ExecutionDetail])
async def detail(execution_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.detail(db, ctx, execution_id))


@router.get("/{execution_id}/events", response_model=ApiResponse[list[EventOut]])
async def events(execution_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.events(db, ctx, execution_id))


@router.get("/{execution_id}/tool-calls", response_model=ApiResponse[list[ToolCallOut]])
async def tool_calls(execution_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.tool_calls(db, ctx, execution_id))


@router.get("/{execution_id}/model-calls", response_model=ApiResponse[list[ModelCallOut]])
async def model_calls(execution_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.model_calls(db, ctx, execution_id))


@router.post("/{execution_id}/cancel", response_model=ApiResponse[CancelOut])
async def cancel(execution_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.cancel(db, ctx, execution_id))


@router.post("/{execution_id}/tool-calls/{tool_call_id}/decision", response_model=ApiResponse[None])
async def decide(execution_id: uuid.UUID, tool_call_id: uuid.UUID, data: ApprovalIn, ctx: Ctx, db: Db):
    await service.decide(db, ctx, execution_id, tool_call_id, data.decision)
    return ok()


@router.get("/{execution_id}/stream")
async def stream(
    request: Request, execution_id: uuid.UUID, ctx: Ctx, db: Db, last_event_id: str = Header("0", alias="Last-Event-ID")
):
    if not re.fullmatch(r"\d+(-\d+)?", last_event_id):
        raise BadRequest("Last-Event-ID 格式不正确")
    e = await service.get_own(db, ctx, execution_id)
    await db.close()  # 长连接期间不占用数据库连接

    async def still_allowed() -> bool:
        try:
            async with get_sessionmaker()() as session:
                await service.get_own(session, await current_context(request, session), e.id)
        except AppError:
            return False
        return True

    return StreamingResponse(
        service.sse(e.id, last_event_id, still_allowed),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
