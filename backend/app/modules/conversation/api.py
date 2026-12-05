import uuid

from fastapi import APIRouter

from app.api.deps import Ctx, Db, PageNo, PageSize, require
from app.core.response import ApiResponse, Page, Schema, ok
from app.modules.conversation import service
from app.modules.conversation.schemas import (
    ConversationIn,
    ConversationOut,
    MessageOut,
    RenameIn,
    RerunIn,
    SendIn,
    TestConversationIn,
)
from app.modules.execution.schemas import ExecutionOut

router = APIRouter(prefix="/conversations", tags=["会话"], dependencies=[require("agent:use")])


class SendOut(Schema):
    message: MessageOut
    execution: ExecutionOut


@router.get("", response_model=ApiResponse[Page[ConversationOut]])
async def list_conversations(ctx: Ctx, db: Db, page: PageNo = 1, size: PageSize = 50, keyword: str = ""):
    items, total = await service.list_own(db, ctx, page, size, keyword)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.post("", response_model=ApiResponse[ConversationOut])
async def create(data: ConversationIn, ctx: Ctx, db: Db):
    c = await service.create(db, ctx, data.agent_id, data.team_id, data.title, data.variables)
    return ok((await service.to_out(db, [c]))[0])


@router.post("/test", response_model=ApiResponse[ConversationOut])
async def create_test(data: TestConversationIn, ctx: Ctx, db: Db):
    c = await service.create_test(db, ctx, data.agent_id, data.variables)
    return ok((await service.to_out(db, [c]))[0])


@router.get("/test/latest", response_model=ApiResponse[ConversationOut | None])
async def latest_test(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    """自己在这个 Agent 上最近的调试会话，没有就返回空。"""
    c = await service.latest_test(db, ctx, agent_id)
    return ok((await service.to_out(db, [c]))[0] if c else None)


@router.patch("/{conversation_id}", response_model=ApiResponse[ConversationOut])
async def rename(conversation_id: uuid.UUID, data: RenameIn, ctx: Ctx, db: Db):
    c = await service.rename(db, ctx, conversation_id, data.title)
    return ok((await service.to_out(db, [c]))[0])


@router.delete("/{conversation_id}", response_model=ApiResponse[None])
async def remove(conversation_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.remove(db, ctx, conversation_id)
    return ok()


@router.get("/{conversation_id}/messages", response_model=ApiResponse[list[MessageOut]])
async def messages(conversation_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok([MessageOut.model_validate(m) for m in await service.messages(db, ctx, conversation_id)])


@router.post("/{conversation_id}/messages", response_model=ApiResponse[SendOut])
async def send(conversation_id: uuid.UUID, data: SendIn, ctx: Ctx, db: Db):
    m, e = await service.send(db, ctx, conversation_id, data.content, data.expected_revision)
    return ok(SendOut(message=MessageOut.model_validate(m), execution=ExecutionOut.model_validate(e)))


@router.post("/{conversation_id}/rerun", response_model=ApiResponse[ExecutionOut])
async def rerun(conversation_id: uuid.UUID, ctx: Ctx, db: Db, data: RerunIn | None = None):
    e = await service.rerun(db, ctx, conversation_id, data.expected_revision if data else None)
    return ok(ExecutionOut.model_validate(e))


@router.get("/{conversation_id}/executions", response_model=ApiResponse[list[ExecutionOut]])
async def executions(conversation_id: uuid.UUID, ctx: Ctx, db: Db):
    from app.modules.execution.service import of_conversation

    c = await service.get_own(db, ctx, conversation_id)
    return ok(await of_conversation(db, ctx, c.id))
