import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import trace_id_var
from app.core.errors import BadRequest, Concealed, Conflict
from app.db.query import like, paginate
from app.modules.agent import access, checks, variables, versions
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


async def require_writable(db: AsyncSession, c: Conversation, *, lock: bool) -> None:
    """改会话（发消息、重新执行、改标题、删除）前调用：Agent 归档后，会话只能看。取消任务不走这里。

    lock=True（改标题、删除）：先锁会话行，再对 Agent 行加共享锁，和归档排队。
    lock=False（发消息、重新执行）：只读状态不加锁。调试接下来会自己锁住 Agent 再查一次；
    这里再加共享锁的话，两个人同时调试同一个 Agent 会互相等。普通会话开跑前 Worker 还会再查。
    加锁顺序固定为“会话 → Agent”。"""
    stmt = select(AgentDefinition.status).where(AgentDefinition.id == c.agent_id)
    if lock:
        await db.execute(select(Conversation.id).where(Conversation.id == c.id).with_for_update())
        stmt = stmt.with_for_update(read=True)
    if await db.scalar(stmt) == "archived":
        raise Conflict("Agent 已归档，会话只能查看，不能发消息、重新执行、改标题或删除", code="AGENT_ARCHIVED")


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
    db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, team_id: uuid.UUID, title: str,
    values: dict[str, str] | None = None,
) -> Conversation:  # fmt: skip
    a = await access.require_usable(db, ctx, agent_id, team_id)
    # 变量值按线上版本的定义检查
    v = await db.get(AgentVersion, a.current_version_id)
    filled = variables.values_for_new_conversation(list(v.variables or []), values or {})
    c = Conversation(title=title, agent_id=agent_id, team_id=team_id, user_id=ctx.user_id, created_by=ctx.user_id,
                     variables=filled)  # fmt: skip
    db.add(c)
    await db.commit()
    return c


async def create_test(
    db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID, values: dict[str, str] | None = None
) -> Conversation:
    """草稿测试会话，只有能管理这个 Agent 的人能建。变量值按草稿现在的定义检查。"""
    a = await agents.get_managed(db, ctx, agent_id)
    agents.require_editable(a)
    filled = variables.values_for_new_conversation(list(a.variables or []), values or {})
    c = Conversation(
        title=f"测试：{a.name}", agent_id=a.id, team_id=a.team_id, user_id=ctx.user_id, is_test=True,
        created_by=ctx.user_id, variables=filled,
    )  # fmt: skip
    db.add(c)
    audit.record(db, ctx, "agent.test", "agent", a.id)
    await db.commit()
    return c


async def latest_test(db: AsyncSession, ctx: AccessContext, agent_id: uuid.UUID) -> Conversation | None:
    """自己最近的调试会话，用来在工作台里接着调试。只找本人的、这个 Agent 的、没删除的；
    换了 Agent、换了账号都找不到别人的。没权限管理这个 Agent 时和“不存在”一样。"""
    a = await agents.get_managed(db, ctx, agent_id)
    stmt = (
        select(Conversation)
        .where(Conversation.agent_id == a.id, Conversation.user_id == ctx.user_id, Conversation.is_test,
               Conversation.status == "active")
        .order_by(Conversation.updated_at.desc())
        .limit(1)
    )  # fmt: skip
    return await db.scalar(stmt)


async def rename(db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID, title: str) -> Conversation:
    c = await get_own(db, ctx, conversation_id)
    await require_writable(db, c, lock=True)
    c.title = title
    await db.commit()
    return c


async def remove(db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID) -> None:
    c = await get_own(db, ctx, conversation_id)
    await require_writable(db, c, lock=True)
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


async def _version_for(
    db: AsyncSession, ctx: AccessContext, c: Conversation, expected_revision: int | None
) -> tuple[AgentVersion, int | None]:
    """返回（要运行的版本、调试时实际用的草稿 revision）。"""
    if c.is_test:
        # 锁住 Agent：检查草稿、生成或复用调试版本、建执行记录在同一个事务里，
        # 和改草稿、发布、归档、删除排队，不会拿旧草稿调试
        a = await agents.get_managed(db, ctx, c.agent_id, lock=True)
        agents.require_editable(a)
        # 调试的必须是界面上那份已保存的草稿：带上看到的 revision，对不上就拒绝
        if expected_revision is None:
            raise BadRequest("调试要带上草稿的 revision", code="AGENT_REVISION_REQUIRED")
        agents.require_revision(a, expected_revision)
        # 调试要真的调用模型，所以按“调试”检查当前草稿（没密钥算错误）。复用调试版本也每次都查
        (await checks.check_draft(db, ctx, a, need_key=True)).raise_if_failed("调试")
        return await agents.test_version(db, ctx, a), a.revision
    a = await access.require_usable(db, ctx, c.agent_id, c.team_id)
    version = await db.get(AgentVersion, a.current_version_id)
    if version is None:
        raise BadRequest("Agent 尚未发布")
    return version, None


def require_compatible(version: AgentVersion, c: Conversation) -> None:
    """会话里固定的变量值，要符合这次要运行的版本的变量定义。不符合就拒绝，提示新建会话。"""
    if problem := variables.incompatibility(list(version.variables or []), dict(c.variables or {}),
                                            version.system_prompt):  # fmt: skip
        raise Conflict(f"{problem}。请新建会话", code="AGENT_VARIABLES_CHANGED")


async def _lock_idle(db: AsyncSession, c: Conversation) -> None:
    await db.execute(select(Conversation.id).where(Conversation.id == c.id).with_for_update())
    running = await db.scalar(
        select(Execution.id).where(Execution.conversation_id == c.id, Execution.status.in_(states.ACTIVE))
    )
    if running:
        raise Conflict("上一条消息还在执行", code="EXECUTION_ACTIVE")


async def _start(
    db: AsyncSession, ctx: AccessContext, c: Conversation, message: Message, expected_revision: int | None
) -> Execution:
    version, draft_revision = await _version_for(db, ctx, c, expected_revision)
    require_compatible(version, c)
    # 按版本锁定的模型检查，不看路由：模型和供应商启用、团队有授权、有密钥、配置没变、具备需要的能力
    pin = await versions.pin_of(db, version.id)
    runtime = await models.check_pinned(
        db, pin.deployment_id if pin else None, pin.fingerprint if pin else None, c.team_id,
        versions.required_capabilities(version.tools, version.permission_policy),
    )  # fmt: skip
    if runtime != version.runtime_type:
        raise BadRequest("运行时与模型不匹配，请重新发布这个 Agent")
    e = Execution(
        conversation_id=c.id,
        user_message_id=message.id,
        agent_id=c.agent_id,
        agent_version_id=version.id,
        runtime_type=version.runtime_type,
        model_id=pin.deployment_id,
        user_id=ctx.user_id,
        team_id=c.team_id,
        trace_id=trace_id_var.get(),
        draft_revision=draft_revision,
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
    db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID, content: str, expected_revision: int | None = None
) -> tuple[Message, Execution]:
    c = await get_own(db, ctx, conversation_id)
    await _lock_idle(db, c)
    await require_writable(db, c, lock=False)
    last = await db.scalar(select(func.max(Message.seq)).where(Message.conversation_id == c.id))
    if not last and c.title == "新会话":
        c.title = content.strip().splitlines()[0][:40]
    m = Message(conversation_id=c.id, seq=(last or 0) + 1, role="user", content=content)
    db.add(m)
    await db.flush()
    return m, await _start(db, ctx, c, m, expected_revision)


async def rerun(
    db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID, expected_revision: int | None = None
) -> Execution:
    """重新执行最后一条用户消息。旧回答保留在数据库里，但不再显示，也不进入上下文。"""
    c = await get_own(db, ctx, conversation_id)
    await _lock_idle(db, c)
    await require_writable(db, c, lock=False)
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
    return await _start(db, ctx, c, m, expected_revision)
