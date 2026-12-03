"""工具网关：模型发起的每一次工具调用都必须经过这里。

检查顺序：名字在本次执行的白名单 → 数据库里现在仍然授权 → 参数符合结构 → 需要时人工确认。
任何一步不通过都不执行，并留下记录。
"""

import asyncio
import hashlib
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from sqlalchemy import select, update

from app.adapters.mcp.session import McpResult, McpSession
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_sessionmaker
from app.modules.agent.models import AgentVersion
from app.modules.capability.approval import ApprovalProvider, ApprovalRequest
from app.modules.capability.models import ToolDefinition
from app.modules.capability.service import usable_by
from app.modules.execution.models import ToolCall
from app.modules.execution.recorder import Recorder
from app.modules.mcp.models import McpServer
from app.modules.mcp.service import target_of
from app.modules.runtime.base import ToolOutcome, ToolSpec

MAX_ARGS_CHARS = 100_000


def exposed_name(server_code: str, tool_name: str) -> str:
    """模型接口只接受字母、数字、下划线和短横线，且总长有限。"""
    name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{server_code}__{tool_name}")
    if len(name) > 50 or name != f"{server_code}__{tool_name}":
        name = f"{name[:41]}_{hashlib.sha256(f'{server_code}/{tool_name}'.encode()).hexdigest()[:8]}"
    return name


def specs_of(version: AgentVersion) -> list[ToolSpec]:
    if version.permission_policy == "no_tools":
        return []
    return [
        ToolSpec(
            exposed_name(t["server_code"], t["tool_name"]),
            uuid.UUID(t["tool_id"]),
            t["server_code"],
            t["tool_name"],
            t["description"],
            t["input_schema"],
        )
        for t in version.tools
    ]


@dataclass
class _Grant:
    tool: ToolDefinition
    server: McpServer


class ToolGateway:
    def __init__(
        self,
        execution_id: uuid.UUID,
        team_id: uuid.UUID,
        version: AgentVersion,
        recorder: Recorder,
        approval: ApprovalProvider,
    ):
        self._execution_id, self._team_id, self._version = execution_id, team_id, version
        self._recorder, self._approval = recorder, approval
        self.specs = {s.exposed_name: s for s in specs_of(version)}
        self._sessions: dict[uuid.UUID, McpSession] = {}
        self._session_lock = asyncio.Lock()

    async def close(self) -> None:
        sessions, self._sessions = list(self._sessions.values()), {}
        await asyncio.gather(*(s.__aexit__() for s in sessions), return_exceptions=True)

    async def invoke(self, exposed: str, arguments: Any) -> ToolOutcome:
        spec = self.specs.get(exposed)
        call = ToolCall(
            id=uuid.uuid4(),
            execution_id=self._execution_id,
            tool_id=spec.tool_id if spec else None,
            server_code=spec.server_code if spec else "",
            tool_name=(spec.tool_name if spec else exposed)[:200],
            arguments=arguments if isinstance(arguments, dict) else {"_raw": str(arguments)[:2000]},
            status="CHECKING",
        )
        if len(str(call.arguments)) > MAX_ARGS_CHARS:
            call.arguments = {"_raw": "参数过大，已省略"}
            spec = None
        async with get_sessionmaker()() as db:
            db.add(call)
            await db.commit()
        start = time.monotonic()
        try:
            return await self._checked(call, spec, arguments, start)
        except asyncio.CancelledError:
            await self._finish(call, "CANCELLED", start, error="执行被取消")
            raise
        except AppError as e:
            return await self._finish(call, "FAILED", start, error=e.message)
        except Exception as e:
            return await self._finish(call, "FAILED", start, error=f"工具执行异常：{type(e).__name__}")

    async def _checked(self, call: ToolCall, spec: ToolSpec | None, args: Any, start: float) -> ToolOutcome:
        if spec is None:
            return await self._finish(call, "DENIED", start, error="工具没有授权给当前 Agent，或参数过大")
        grant = await self._load_grant(spec)
        if grant is None:
            return await self._finish(call, "DENIED", start, error="工具已停用，或团队已没有权限")
        if problem := _validate(spec.input_schema, args):
            return await self._finish(call, "DENIED", start, error=f"参数不正确：{problem}")
        confirm = self._version.permission_policy == "confirm_all" or grant.tool.permission_policy == "confirm"
        if confirm:
            await self._update(call, "PENDING_APPROVAL")
            if not await self._approval.wait(ApprovalRequest(self._execution_id, call.id, spec.tool_name)):
                return await self._finish(call, "REJECTED", start, error="用户没有同意执行这个工具")
            # 等待期间授权可能被收回，执行前再查一次
            if await self._load_grant(spec) is None:
                return await self._finish(call, "DENIED", start, error="工具已停用，或团队已没有权限")
        await self._update(call, "RUNNING")
        result = await self._call(grant.server, spec.tool_name, args)
        if result.is_error:
            return await self._finish(call, "FAILED", start, error=result.text or "工具返回错误")
        return await self._finish(call, "SUCCESS", start, text=result.text)

    async def _load_grant(self, spec: ToolSpec) -> _Grant | None:
        async with get_sessionmaker()() as db:
            stmt = (
                select(ToolDefinition, McpServer)
                .join(McpServer, McpServer.id == ToolDefinition.server_id)
                .where(ToolDefinition.id == spec.tool_id, usable_by(self._team_id))
            )
            row = (await db.execute(stmt)).first()
        return _Grant(*row) if row else None

    async def _call(self, server: McpServer, name: str, args: dict[str, Any]) -> McpResult:
        limit = get_settings().tool_timeout_seconds
        session = await self._session(server)
        try:
            async with asyncio.timeout(limit + 5):
                return await session.call_tool(name, args, limit)
        except TimeoutError as e:
            raise AppError("工具执行超时") from e

    async def _session(self, server: McpServer) -> McpSession:
        async with self._session_lock:
            if server.id not in self._sessions:
                self._sessions[server.id] = await McpSession(target_of(server)).__aenter__()
            return self._sessions[server.id]

    async def _update(self, call: ToolCall, status: str, **values: Any) -> None:
        call.status = status
        for k, v in values.items():
            setattr(call, k, v)
        async with get_sessionmaker()() as db:
            # 只写这几列，不覆盖审批接口写入的字段
            await db.execute(update(ToolCall).where(ToolCall.id == call.id).values(status=status, **values))
            await db.commit()
        await self._recorder.emit(
            "tool_call",
            {
                "id": str(call.id),
                "server": call.server_code,
                "tool_name": call.tool_name,
                "status": status,
                "duration_ms": call.duration_ms,
                "summary": _summary(call.error_message or call.result),
            },
        )

    async def _finish(
        self, call: ToolCall, status: str, start: float, *, text: str | None = None, error: str | None = None
    ) -> ToolOutcome:
        limit = get_settings().max_tool_result_chars
        body = text if text is not None else error or ""
        if len(body) > limit:
            body = body[:limit] + f"\n[结果过长，只保留前 {limit} 个字符]"
        await self._update(
            call,
            status,
            result=body if text is not None else None,
            error_message=None if text is not None else body,
            duration_ms=int((time.monotonic() - start) * 1000),
        )
        return ToolOutcome(body, is_error=text is None)


def _validate(schema: dict[str, Any], args: Any) -> str | None:
    if not isinstance(args, dict):
        return "不是合法的 JSON 对象"
    try:
        error = next(iter(Draft202012Validator(schema).iter_errors(args)), None)
    except SchemaError:
        return "工具的参数定义有误"
    return error.message[:300] if error else None


def _summary(text: str | None) -> str | None:
    return None if text is None else text if len(text) <= 200 else text[:200] + "…"
