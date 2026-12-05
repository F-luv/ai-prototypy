import json
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Concealed, Conflict
from app.core.logging import mask
from app.db.query import paginate
from app.db.session import get_sessionmaker
from app.modules.agent.models import AgentDefinition, AgentVersion, AgentVersionModel
from app.modules.audit import service as audit
from app.modules.execution import states, stream, visibility
from app.modules.execution.models import Execution, ExecutionEvent, ModelCall, ToolCall
from app.modules.execution.schemas import CancelOut, EventOut, ExecutionDetail, ExecutionOut, ModelCallOut, ToolCallOut
from app.modules.identity import public as identity
from app.modules.model import public as model_center
from app.modules.organization import public as organization
from app.modules.permission.context import AccessContext

# 失去权限后，实时连接最多还能存活这么久（另加一次读取的等待，最多 5 秒）
STREAM_RECHECK_SECONDS = 2


def visible(ctx: AccessContext, stmt: Select) -> Select:
    """本人的、自己当负责人的团队的；有全局查看权限的看全部。"""
    if ctx.has("execution:view_all"):
        return stmt
    return stmt.where(
        or_(
            (Execution.user_id == ctx.user_id) & Execution.team_id.in_(ctx.team_ids),
            Execution.team_id.in_(ctx.lead_team_ids),
        )
    )


async def get_visible(db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID) -> Execution:
    e = await db.scalar(visible(ctx, select(Execution).where(Execution.id == execution_id)))
    if not e:
        raise Concealed("执行记录不存在")
    return e


async def get_own(db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID) -> Execution:
    """能看内容的人才能用：实时连接、确认工具。"""
    e = await get_visible(db, ctx, execution_id)
    if not await visibility.readable(db, ctx, [e]):
        raise Concealed("执行记录不存在")
    return e


async def to_out(db: AsyncSession, ctx: AccessContext, rows: list[Execution]) -> list[ExecutionOut]:
    async def names(id_col, name_col, ids):
        return dict((await db.execute(select(id_col, name_col).where(id_col.in_(ids)))).all())

    agents = await names(AgentDefinition.id, AgentDefinition.name, {r.agent_id for r in rows})
    versions = await names(AgentVersion.id, AgentVersion.version_no, {r.agent_version_id for r in rows})
    models = await model_center.names(db, {r.model_id for r in rows})
    users = await identity.accounts(db, {r.user_id for r in rows})
    teams = await organization.team_names(db, {r.team_id for r in rows})
    readable = await visibility.readable(db, ctx, rows)
    return [
        ExecutionOut.model_validate(r).model_copy(
            update={
                "agent_name": agents[r.agent_id],
                "agent_version_no": versions[r.agent_version_id],
                "model_name": models[r.model_id],
                "username": users[r.user_id].username,
                "team_name": teams[r.team_id],
                "error_message": visibility.error_text(r.error_code, r.error_message, r.id in readable),
            }
        )
        for r in rows
    ]


async def list_visible(
    db: AsyncSession, ctx: AccessContext, page: int, size: int, status: str, agent_id: uuid.UUID | None
):
    stmt = visible(ctx, select(Execution)).order_by(Execution.created_at.desc())
    if status:
        stmt = stmt.where(Execution.status == status)
    if agent_id:
        stmt = stmt.where(Execution.agent_id == agent_id)
    rows, total = await paginate(db, stmt, page, size)
    return await to_out(db, ctx, rows), total


async def of_conversation(db: AsyncSession, ctx: AccessContext, conversation_id: uuid.UUID) -> list[ExecutionOut]:
    stmt = select(Execution).where(Execution.conversation_id == conversation_id).order_by(Execution.created_at)
    return await to_out(db, ctx, list(await db.scalars(stmt)))


async def _opened(db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID) -> tuple[Execution, bool]:
    """返回（执行，能不能看内容）。"""
    e = await get_visible(db, ctx, execution_id)
    return e, bool(await visibility.readable(db, ctx, [e]))


async def detail(db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID) -> ExecutionDetail:
    e, full = await _opened(db, ctx, execution_id)
    out = (await to_out(db, ctx, [e]))[0]
    return ExecutionDetail(
        **out.model_dump(),
        result=mask(e.result) if full else None,
        trace_id=e.trace_id,
        is_owner=e.user_id == ctx.user_id,
        content_visible=full,
        model_trace=await _model_trace(db, ctx, e),
    )


async def _model_trace(db: AsyncSession, ctx: AccessContext, e: Execution) -> dict | None:
    """实际用的模型配置。进指纹的字段开跑前核对过和版本锁定的一样，所以从锁定记录取；超时单独记在执行记录上。
    不含密钥和请求头；接口地址只给能管理模型的人。"""
    if e.model_fingerprint is None:
        return None
    pin = await db.get(AgentVersionModel, e.agent_version_id)
    config = dict(pin.config) if pin else {}
    if not (ctx.is_admin or ctx.has("model:manage")):
        config.pop("base_url", None)
    config.pop("timeout_seconds", None)  # 锁定时的超时，不一定是实际用的
    # Agent 级参数在版本里，版本不可变；开跑前按锁定的配置核对过，所以“模型配置 + Agent 覆盖”就是实际发送的
    version = await db.get(AgentVersion, e.agent_version_id)
    params = dict(version.model_params or {}) if version else {}
    sent = model_center.params.effective(config.get("temperature"), config.get("max_output_tokens"), params)
    return config | {
        "deployment_id": str(e.model_id),
        "fingerprint": e.model_fingerprint,
        "fp_version": e.model_fp_version,
        "timeout_seconds": e.model_timeout_seconds,
        "agent_params": params,
        "effective_params": sent,
    }


async def _event_rows(db: AsyncSession, execution_id: uuid.UUID) -> list[ExecutionEvent]:
    stmt = select(ExecutionEvent).where(ExecutionEvent.execution_id == execution_id).order_by(ExecutionEvent.seq)
    return list(await db.scalars(stmt))


async def events(db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID) -> list[EventOut]:
    e, full = await _opened(db, ctx, execution_id)
    return [visibility.event(x, full) for x in await _event_rows(db, e.id)]


async def tool_calls(db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID) -> list[ToolCallOut]:
    e, full = await _opened(db, ctx, execution_id)
    stmt = select(ToolCall).where(ToolCall.execution_id == e.id).order_by(ToolCall.created_at)
    return [visibility.tool_call(t, full) for t in await db.scalars(stmt)]


async def model_calls(db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID) -> list[ModelCallOut]:
    e, full = await _opened(db, ctx, execution_id)
    stmt = select(ModelCall).where(ModelCall.execution_id == e.id).order_by(ModelCall.created_at)
    return [visibility.model_call(m, full) for m in await db.scalars(stmt)]


async def cancel(db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID) -> CancelOut:
    e = await get_visible(db, ctx, execution_id)
    if e.user_id != ctx.user_id and not ctx.is_admin:
        raise Concealed("执行记录不存在")
    now = datetime.now(UTC)
    # 还没开始的任务没有底层进程，可以直接取消
    if await states.transition(
        db,
        e.id,
        states.CANCELLED,
        frm={states.PENDING, states.QUEUED},
        cancel_requested_at=now,
        cancel_requested_by=ctx.user_id,
        end_time=now,
        terminated_at=now,
    ):
        audit.record(db, ctx, "execution.cancel", "execution", e.id, stage="queued")
        await db.commit()
        await stream.publish(e.id, "status", {"status": states.CANCELLED})
        await stream.publish(e.id, "done", {"status": states.CANCELLED})
        return CancelOut(status=states.CANCELLED, cancel_requested=True, message="任务还没开始，已取消")
    result = await db.execute(
        update(Execution)
        .where(Execution.id == e.id, Execution.status.in_({states.RUNNING, states.WAITING_APPROVAL}))
        .values(
            # 重复点击时保留第一次的时间
            cancel_requested_at=func.coalesce(Execution.cancel_requested_at, now),
            cancel_requested_by=ctx.user_id,
        )
    )
    if not result.rowcount:  # type: ignore[attr-defined]
        await db.rollback()
        raise Conflict("任务已经结束，不能取消")
    audit.record(db, ctx, "execution.cancel", "execution", e.id, stage="running")
    await db.commit()
    await db.refresh(e)
    return CancelOut(status=e.status, cancel_requested=True, message="已请求停止，等待执行进程确认")


async def decide(
    db: AsyncSession, ctx: AccessContext, execution_id: uuid.UUID, tool_call_id: uuid.UUID, decision: str
) -> None:
    """人工确认只能由发起对话的本人操作。"""
    e = await get_own(db, ctx, execution_id)
    if e.status != states.WAITING_APPROVAL:
        raise BadRequest("当前没有等待确认的工具")
    result = await db.execute(
        update(ToolCall)
        .where(ToolCall.id == tool_call_id, ToolCall.execution_id == e.id, ToolCall.status == "PENDING_APPROVAL")
        .values(
            status="APPROVED" if decision == "approve" else "REJECTED",
            approval_decided_by=ctx.user_id,
            approval_decided_at=datetime.now(UTC),
        )
    )
    if not result.rowcount:  # type: ignore[attr-defined]
        raise Conflict("这次确认已经处理过了")
    audit.record(db, ctx, f"tool_call.{decision}", "tool_call", tool_call_id, execution=str(e.id))
    await db.commit()


def _sse(event: str, data: str, event_id: str | None = None) -> str:
    head = f"id: {event_id}\n" if event_id else ""
    return f"{head}event: {event}\ndata: {data}\n\n"


async def sse(
    execution_id: uuid.UUID, last_id: str, still_allowed: Callable[[], Awaitable[bool]]
) -> AsyncIterator[str]:
    """先读 Redis 实时流；流已过期就用数据库里的记录补发。断线后可凭 last_id 续传。

    连接可能开很久，所以每隔几秒重新确认权限，失去权限就断开。
    """
    yield ": connected\n\n"
    checked = time.monotonic()
    while True:
        if time.monotonic() - checked > STREAM_RECHECK_SECONDS:
            if not await still_allowed():
                return
            checked = time.monotonic()
        rows = await stream.read(execution_id, last_id, 5000)
        for event_id, event, data in rows:
            last_id = event_id
            if event != "text_delta":
                data = json.dumps(visibility.owner_payload(json.loads(data)), ensure_ascii=False)
            yield _sse(event, data, event_id)
            if event == "done":
                return
        if rows:
            continue
        yield ": ping\n\n"
        async with get_sessionmaker()() as db:
            e = await db.get(Execution, execution_id)
            if e is None or e.status not in states.TERMINAL:
                continue
            if last_id == "0":
                for x in await _event_rows(db, execution_id):
                    payload = visibility.owner_payload(x.payload)
                    yield _sse(x.event_type, json.dumps(payload, ensure_ascii=False))
            # 确认实时流里没有漏掉的内容后再结束
            if not await stream.read(execution_id, last_id, 1):
                yield _sse("done", json.dumps({"status": e.status}))
                return
