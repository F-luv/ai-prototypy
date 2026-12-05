import uuid
from datetime import datetime
from typing import Any, Literal

from app.core.response import InputSchema, Schema


class ExecutionOut(Schema):
    id: uuid.UUID
    conversation_id: uuid.UUID
    user_message_id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str = ""
    agent_version_id: uuid.UUID
    agent_version_no: int = 0
    # 调试执行实际用的草稿 revision（普通会话为空）
    draft_revision: int | None = None
    runtime_type: str
    model_id: uuid.UUID
    model_name: str = ""
    user_id: uuid.UUID
    username: str = ""
    team_id: uuid.UUID
    team_name: str = ""
    status: str
    start_time: datetime | None
    end_time: datetime | None
    duration_ms: int | None
    error_code: str | None
    error_message: str | None
    input_tokens: int
    output_tokens: int
    cancel_requested_at: datetime | None
    terminated_at: datetime | None
    created_at: datetime


class EventOut(Schema):
    seq: int
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


class ToolCallBrief(Schema):
    """工具调用的运行数据，不含参数和结果。"""

    id: uuid.UUID
    execution_id: uuid.UUID
    tool_id: uuid.UUID | None
    server_code: str
    tool_name: str
    status: str
    error_message: str | None
    duration_ms: int | None
    approval_decided_at: datetime | None
    created_at: datetime


class ToolCallOut(ToolCallBrief):
    # 参数和结果只给本人看
    arguments: dict[str, Any] | None = None
    result: str | None = None


class ModelCallOut(Schema):
    id: uuid.UUID
    model_name: str
    status: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    stop_reason: str | None
    duration_ms: int | None
    error_message: str | None
    created_at: datetime


class ExecutionDetail(ExecutionOut):
    # 回答正文只给本人看
    result: str | None = None
    trace_id: str | None = None
    is_owner: bool = False
    content_visible: bool = False
    # 这次实际用的模型配置。升级前的旧记录没有，为空。接口地址只给能管理模型的人
    model_trace: dict[str, Any] | None = None


class CancelOut(Schema):
    status: str
    cancel_requested: bool
    message: str


class ApprovalIn(InputSchema):
    decision: Literal["approve", "reject"]
