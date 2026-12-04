import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import trace_id_var
from app.core.errors import BadRequest, Concealed, Conflict
from app.db.query import like, paginate
from app.modules.agent import access, checks
from app.modules.agent import service as agents
from app.modules.agent.models import AgentDefinition, AgentVersion
from app.modules.audit import service as audit
from app.modules.conversation.models import Conversation, Message
from app.modules.conversation.schemas import ConversationOut
from app.modules.execution import states, stream
from app.modules.execution.models import Execution
from app.modules.model import public as models
from app.modules.permission.context import AccessContext


async def get_own(db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID) -> Conversation:
    """会话内容只有本人能看，管理员也不行。离开团队，或团队失去 Agent 授权后，也不能再看。"""
    c = await db.get(Conversation, conversation_id)
    if not c or c.user_id != ctx.user_id or c.status == "deleted":
        raise Concealed("会话不存在")
    if c.team_id not in ctx.team_roles and not (c.is_test and ctx.is_admin):
        raise Concealed("会话不存在")
    if not await db.scalar(select(access.granted(c.agent_id, c.team_id))):
        raise Concealed("会话不存在")
    return c


async def to_out(db: AsyncSession, rows: list[Conversation]) -> list[ConversationOut]:
    ids = {r.agent_id for r in rows}
    stmt = select(AgentDefinition.id, AgentDefinition.name).where(AgentDefinition.id.in_(ids))
    names = dict((await db.execute(stmt)).all())
    return [ConversationOut.model_validate(r).model_copy(update={"agent_name": names[r.agent_id]}) for r in rows]


async def list_own(db: AsyncSession, ctx: AccessContext, page: int, size: int, keyword: str):
    stmt = select(Conversation).where(
        Conversation.user_id == ctx.user_id,
        Conversation.team_id.in_(ctx.team_ids),
        ~Conversation.is_test,
        Conversation.status == "active",
        access.granted(Conversation.agent_id, Conversation.team_id),
    )
    if keyword:
        stmt = stmt.where(Conversation.title.ilike(like(keyword)))
    rows, total = await paginate(db, stmt.order_by(Conversation.updated_at.desc()), page, size)
    return await to_out(db, rows), total


async def create(
    db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, team_id: uuid.UUID, title: str
) -> Conversation:
    await access.require_usable(db, ctx, agent_id, team_id)
    c = Conversation(title=title, agent_id=agent_id, team_id=team_id, user_id=ctx.user_id, created_by=ctx.user_id)
    db.add(c)
    await db.commit()
    return c


async def create_test(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> Conversation:
    """草稿测试会话，只有能管理这个 Agent 的人能建。"""
    a = await agents.get_managed(db, ctx, agent_id)
    agents.require_editable(a)
    c = Conversation(
        title=f"测试：{a.name}", agent_id=a.id, team_id=a.team_id, user_id=ctx.user_id, is_test=True,
        created_by=ctx.user_id,
    )  # fmt: skip
    db.add(c)
    audit.record(db, ctx, "agent.test", "agent", a.id)
    await db.commit()
    return c


async def rename(db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID, title: str) -> Conversation:
    c = await get_own(db, ctx, conversation_id)
    c.title = title
    await db.commit()
    return c


async def remove(db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID) -> None:
    c = await get_own(db, ctx, conversation_id)
    active = await db.scalar(
        select(Execution.id).where(Execution.conversation_id == c.id, Execution.status.in_(states.ACTIVE))
    )
    if active:
        raise Conflict("会话正在执行，请先停止")
    c.status = "deleted"  # 执行记录要留存，所以只标记删除
    audit.record(db, ctx, "conversation.delete", "conversation", c.id)
    await db.commit()


async def messages(db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID) -> list[Message]:
    c = await get_own(db, ctx, conversation_id)
    stmt = select(Message).where(Message.conversation_id == c.id, ~Message.superseded).order_by(Message.seq)
    return list(await db.scalars(stmt))


async def _version_for(db: AsyncSession, ctx: AccessContext, c: Conversation) -> AgentVersion:
    if c.is_test:
        a = await agents.get_managed(db, ctx, c.agent_id)
        agents.require_editable(a)
        # 调试要真的调用模型，所以按“调试”检查当前草稿（没密钥算错误）
        (await checks.check_draft(db, ctx, a, need_key=True)).raise_if_failed("调试")
        return await agents.snapshot(db, ctx, a, "test")
    a = await access.require_usable(db, ctx, c.agent_id, c.team_id)
    version = await db.get(AgentVersion, a.current_version_id)
    if version is None:
        raise BadRequest("Agent 尚未发布")
    return version


async def _lock_idle(db: AsyncSession, c: Conversation) -> None:
    await db.execute(select(Conversation.id).where(Conversation.id == c.id).with_for_update())
    running = await db.scalar(
        select(Execution.id).where(Execution.conversation_id == c.id, Execution.status.in_(states.ACTIVE))
    )
    if running:
        raise Conflict("上一条消息还在执行", code="EXECUTION_ACTIVE")


async def _start(db: AsyncSession, ctx: AccessContext, c: Conversation, message: Message) -> Execution:
    version = await _version_for(db, ctx, c)
    model = await models.resolve_route(db, version.model_route_id, c.team_id)
    agents.check_runtime(version.runtime_type, model)
    e = Execution(
        conversation_id=c.id,
        user_message_id=message.id,
        agent_id=c.agent_id,
        agent_version_id=version.id,
        runtime_type=version.runtime_type,
        model_id=model.deployment_id,
        user_id=ctx.user_id,
        team_id=c.team_id,
        trace_id=trace_id_var.get(),
    )
    db.add(e)
    audit.record(db, ctx, "execution.start", "conversation", c.id, agent_version=str(version.id))
    await db.commit()
    await states.transition(db, e.id, states.QUEUED, frm={states.PENDING})
    await db.commit()
    await db.refresh(e)
    await stream.wake_workers()
    return e


async def send(
    db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID, content: str
) -> tuple[Message, Execution]:
    c = await get_own(db, ctx, conversation_id)
    await _lock_idle(db, c)
    last = await db.scalar(select(func.max(Message.seq)).where(Message.conversation_id == c.id))
    if not last and c.title == "新会话":
        c.title = content.strip().splitlines()[0][:40]
    m = Message(conversation_id=c.id, seq=(last or 0) + 1, role="user", content=content)
    db.add(m)
    await db.flush()
    return m, await _start(db, ctx, c, m)


async def rerun(db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID) -> Execution:
    """重新执行最后一条用户消息。旧回答保留在数据库里，但不再显示，也不进入上下文。"""
    c = await get_own(db, ctx, conversation_id)
    await _lock_idle(db, c)
    m = await db.scalar(
        select(Message)
        .where(Message.conversation_id == c.id, Message.role == "user", ~Message.superseded)
        .order_by(Message.seq.desc())
        .limit(1)
    )
    if not m:
        raise BadRequest("会话里还没有消息")
    await db.execute(
        update(Message).where(Message.conversation_id == c.id, Message.seq > m.seq).values(superseded=True)
    )
    return await _start(db, ctx, c, m)
