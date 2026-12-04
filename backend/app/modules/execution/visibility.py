"""执行记录里谁能看什么：管理身份只能看运行数据，内容只有本人能看。

内容指工具参数、工具结果、对话文字和原始错误。这里用“允许清单”，新增字段默认不给别人看。
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.model_errors import SAFE_TEXTS, TEXTS
from app.core.logging import mask, redact
from app.modules.agent.access import granted
from app.modules.conversation.models import Conversation
from app.modules.execution.models import Execution, ExecutionEvent, ModelCall, ToolCall
from app.modules.execution.schemas import EventOut, ModelCallOut, ToolCallBrief, ToolCallOut
from app.modules.permission.context import AccessContext

# 原始错误可能夹带对话内容，给管理者看的文字只由错误码决定
_ERRORS = {
    "TIMEOUT": "执行超时",
    "WORKER_LOST": "执行进程失联，任务中断",
    "WORKER_SHUTDOWN": "服务重启，任务中断",
    "CANCEL_UNCONFIRMED": "没能确认底层任务停止",
    "INTERNAL_ERROR": "平台内部错误",
    "FORBIDDEN": "用户已没有权限",
    "AGENT_DISABLED": "Agent 已停用",
    "MAX_TURNS": "已达到最大轮数，任务没有完成",
    "EMPTY_RESULT": "模型没有返回内容",
    **TEXTS,
    "MODEL_ERROR": "模型服务出错",
    "MODEL_DISABLED": "模型已停用",
    "MODEL_NOT_GRANTED": "团队没有使用这个模型的授权",
    "MODEL_LENGTH": "模型输出超过长度上限",
    "MODEL_REFUSED": "模型拒绝回答",
}
_TOOL_ERRORS = {
    "DENIED": "工具没有授权，或参数不正确",
    "REJECTED": "用户没有同意执行",
    "CANCELLED": "执行被取消",
    "FAILED": "工具执行失败",
}
_EVENT_FIELDS = {
    "status": ("status", "error_code", "tool_call_id"),
    "step": ("label",),
    "tool_call": ("id", "server", "status", "duration_ms"),
    "model_call": ("model_name", "status", "input_tokens", "output_tokens"),
}


async def readable(db: AsyncSession, ctx: AccessContext, rows: Sequence[Execution]) -> set[uuid.UUID]:
    """能看内容的执行：本人的，现在还是团队成员，团队还有这个 Agent 的授权。"""
    mine = [r.id for r in rows if r.user_id == ctx.user_id]
    if not mine or not ctx.has("agent:use"):
        return set()
    in_team = Execution.team_id.in_(ctx.team_ids)
    if ctx.is_admin:  # 管理员可以测试别的团队的草稿
        in_team = or_(in_team, Conversation.is_test)
    stmt = (
        select(Execution.id)
        .join(Conversation, Conversation.id == Execution.conversation_id)
        .where(Execution.id.in_(mine), in_team, granted(Execution.agent_id, Execution.team_id))
    )
    return set(await db.scalars(stmt))


def error_text(code: str | None, raw: str | None, full: bool) -> str | None:
    if full:
        return mask(raw)
    # 平台写死的模型错误不含内容，管理者排查要用。“：”后面是供应商原文，不给
    if raw and (safe := raw.split("：")[0]) in SAFE_TEXTS:
        return safe
    return _ERRORS.get(code or "", "执行失败") if code or raw else None


def _tool_name(server: str, name: str) -> str:
    """没有服务名，说明工具名是模型编的，可能夹带内容。"""
    return name if server else "未知工具"


def tool_call_brief(t: ToolCall) -> ToolCallBrief:
    return ToolCallBrief.model_validate(t).model_copy(
        update={
            "tool_name": _tool_name(t.server_code, t.tool_name),
            "error_message": _TOOL_ERRORS.get(t.status),
        }
    )


def tool_call(t: ToolCall, full: bool) -> ToolCallOut:
    if not full:
        return ToolCallOut(**tool_call_brief(t).model_dump())
    out = ToolCallOut.model_validate(t)
    return out.model_copy(
        update={
            "arguments": mask(out.arguments),
            "result": mask(out.result),
            "error_message": mask(out.error_message),
        }
    )


def model_call(m: ModelCall, full: bool) -> ModelCallOut:
    out = ModelCallOut.model_validate(m)
    if full:
        return out.model_copy(update={"error_message": mask(out.error_message)})
    message = error_text("MODEL_ERROR", out.error_message, False) if out.error_message else None
    return out.model_copy(update={"error_message": message})


def owner_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: redact(v) if isinstance(v, str) else v for k, v in payload.items()}


def event(x: ExecutionEvent, full: bool) -> EventOut:
    out = EventOut.model_validate(x)
    if full:
        return out.model_copy(update={"payload": owner_payload(x.payload)})
    p = {k: x.payload[k] for k in _EVENT_FIELDS.get(x.event_type, ()) if k in x.payload}
    if x.event_type == "tool_call":
        p["tool_name"] = _tool_name(x.payload.get("server", ""), x.payload.get("tool_name", ""))
    if x.event_type == "status" and (message := error_text(p.get("error_code"), x.payload.get("error_message"), False)):
        p["error_message"] = message
    return out.model_copy(update={"payload": p})
