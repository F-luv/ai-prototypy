from app.adapters.claude.runtime import ClaudeRuntime
from app.adapters.generic.runtime import GenericRuntime
from app.core.errors import AppError
from app.modules.runtime.base import AgentRuntime

_runtimes: dict[str, AgentRuntime] = {}


def register(runtime: AgentRuntime) -> None:
    _runtimes[runtime.runtime_type] = runtime


def get_runtime(runtime_type: str) -> AgentRuntime:
    if runtime_type not in _runtimes:
        raise AppError(f"未知的运行时 {runtime_type}")
    return _runtimes[runtime_type]


register(ClaudeRuntime())
register(GenericRuntime())
