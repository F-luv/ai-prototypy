"""Runtime 抽象：只规定输入、输出和事件出口。各 Runtime 内部怎么跑互不影响。"""

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.errors import AppError
from app.modules.model.service import ResolvedModel


class RuntimeFailure(AppError):
    """运行失败。message 会展示给用户，不能含密钥。"""

    code = "RUNTIME_FAILED"


@dataclass(frozen=True)
class ToolSpec:
    """暴露给模型的工具。exposed_name 是模型看到的名字。"""

    exposed_name: str
    tool_id: uuid.UUID
    server_code: str
    tool_name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class Turn:
    role: str
    content: str


@dataclass
class ModelCallInfo:
    model_name: str
    status: str = "success"
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    stop_reason: str | None = None
    duration_ms: int | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class ToolOutcome:
    text: str
    is_error: bool


class ToolInvoker(Protocol):
    """唯一的工具出口。Runtime 不能绕过它直接执行工具。"""

    async def invoke(self, exposed_name: str, arguments: Any) -> ToolOutcome: ...


class EventSink(Protocol):
    async def text_delta(self, text: str) -> None: ...

    async def thinking(self) -> None:
        """只通知“正在思考”，不传思考内容。"""

    async def note(self, text: str) -> None:
        """工具调用之前的中间说明，不属于最终回答。"""

    async def model_call(self, info: ModelCallInfo) -> None: ...


@dataclass
class RuntimeRequest:
    execution_id: uuid.UUID
    conversation_id: uuid.UUID
    model: ResolvedModel
    system_prompt: str
    history: list[Turn]
    user_input: str
    max_turns: int
    tools: list[ToolSpec] = field(default_factory=list)
    resume_session_id: str | None = None


@dataclass
class RuntimeResult:
    text: str
    session_id: str | None = None


class AgentRuntime(ABC):
    runtime_type: str

    @abstractmethod
    async def run(self, req: RuntimeRequest, sink: EventSink, tools: ToolInvoker) -> RuntimeResult:
        """执行一次。被取消时必须先释放自己的子进程和连接，再抛出 CancelledError。"""
