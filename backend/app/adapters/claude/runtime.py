"""Claude Runtime：官方 Claude Agent SDK。

工具安全有四层：
  1. tools=[]：内置工具（Bash、读写文件等）一个都不加载，另外再显式列入 disallowed_tools
  2. PreToolUse Hook：名字不在白名单就拒绝，Hook 自己出错也按拒绝处理
  3. can_use_tool：不预先放行任何工具，每次都要经过这里
  4. 工具网关：再按数据库里的最新授权检查一遍
MCP 服务由平台代理，Claude 子进程拿不到 MCP 地址和密钥。
模型也由平台代理（见 relay.py），Claude 子进程拿不到真正的 API Key。
"""

import asyncio
import contextlib
import json
import os
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    HookMatcher,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    SdkMcpTool,
    StreamEvent,
    TextBlock,
    ToolUseBlock,
    create_sdk_mcp_server,
)

from app.adapters.claude.relay import ModelRelay
from app.adapters.model_errors import scrub
from app.core.config import get_settings
from app.modules.runtime.base import (
    AgentRuntime,
    EventSink,
    ModelCallInfo,
    RuntimeFailure,
    RuntimeRequest,
    RuntimeResult,
    ToolInvoker,
    ToolSpec,
)

SERVER = "aap"
PREFIX = f"mcp__{SERVER}__"
BUILTIN_TOOLS = [
    "Bash", "BashOutput", "KillShell", "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep",
    "WebFetch", "WebSearch", "Agent", "Task", "Skill", "AskUserQuestion", "ListMcpResourcesTool",
    "ReadMcpResourceTool", "Monitor", "Workflow",
]  # fmt: skip
# 子进程会继承父进程环境变量。除了这几个，其余全部清空，防止数据库密码和加密密钥泄露。
KEEP_ENV = {"PATH", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS"}


def build_env(req: RuntimeRequest, home: Path) -> dict[str, str]:
    env = {k: "" for k in os.environ if k not in KEEP_ENV}
    env |= {
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(home / "config"),
        "ANTHROPIC_API_KEY": req.model.api_key or "",
        "ANTHROPIC_BASE_URL": req.model.base_url,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "ENABLE_TOOL_SEARCH": "false",  # 工具都直接给出，不用 SDK 的延迟加载
        "MCP_TOOL_TIMEOUT": str((get_settings().execution_timeout_seconds + 60) * 1000),
    }
    return env


def model_env(m: Any) -> dict[str, str]:
    """模型参数。Claude SDK 只能通过环境变量设置，而且只影响这个子进程。"""
    env = {"API_TIMEOUT_MS": str(m.timeout_seconds * 1000)}
    if m.max_output_tokens:
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(m.max_output_tokens)
    return env


def _sdk_tool(spec: ToolSpec, tools: ToolInvoker) -> SdkMcpTool[Any]:
    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        out = await tools.invoke(spec.exposed_name, args)
        return {"content": [{"type": "text", "text": out.text}], "is_error": out.is_error}

    return SdkMcpTool(
        name=spec.exposed_name, description=spec.description, input_schema=spec.input_schema, handler=handler
    )


def build_options(req: RuntimeRequest, tools: ToolInvoker, home: Path, on_stderr) -> ClaudeAgentOptions:
    allowed = {PREFIX + t.exposed_name for t in req.tools}

    async def can_use_tool(name: str, _input: dict[str, Any], _ctx: Any):
        if name in allowed:
            return PermissionResultAllow()
        return PermissionResultDeny(message="这个工具没有授权给当前 Agent")

    async def pre_tool_use(data: Any, _tool_use_id: str | None, _ctx: Any) -> dict[str, Any]:
        if data.get("tool_name") in allowed:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "这个工具没有授权给当前 Agent",
            }
        }

    servers: dict[str, Any] = {}
    if req.tools:
        servers[SERVER] = create_sdk_mcp_server(SERVER, tools=[_sdk_tool(t, tools) for t in req.tools])
    return ClaudeAgentOptions(
        tools=[],
        allowed_tools=[],
        disallowed_tools=BUILTIN_TOOLS,
        mcp_servers=servers,
        strict_mcp_config=True,
        setting_sources=[],
        skills=[],
        permission_mode="default",
        can_use_tool=can_use_tool,
        hooks={"PreToolUse": [HookMatcher(hooks=[pre_tool_use], on_failure="block")]},
        system_prompt=req.system_prompt or "你是一个有帮助的助手。",
        model=req.model.model_name,
        max_turns=req.max_turns,
        cwd=home / "workspace",
        env=build_env(req, home) | model_env(req.model),
        include_partial_messages=True,
        # 用户输入原样发送，防止 "@/etc/passwd" 被当成读文件
        verbatim_prompts=True,
        resume=req.resume_session_id,
        fork_session=bool(req.resume_session_id),
        cli_path=get_settings().claude_cli_path,
        stderr=on_stderr,
    )


def render_prompt(req: RuntimeRequest) -> str:
    """能恢复 SDK 会话时只发新消息；不能恢复时把历史对话写进提示。"""
    if req.resume_session_id or not req.history:
        return req.user_input
    lines = [json.dumps({"role": t.role, "content": t.content}, ensure_ascii=False) for t in req.history]
    return "以下是之前的对话记录（JSON，每行一条）：\n" + "\n".join(lines) + "\n\n用户的新消息：\n" + req.user_input


class _Usage:
    """从流式事件里统计每一次模型调用。"""

    def __init__(self, model: str, sink: EventSink):
        self._model, self._sink = model, sink
        self._cur: ModelCallInfo | None = None
        self._start = 0.0

    async def feed(self, ev: dict[str, Any]) -> None:
        kind = ev.get("type")
        if kind == "message_start":
            m = ev["message"]
            u = m.get("usage") or {}
            self._start = time.monotonic()
            self._cur = ModelCallInfo(
                model_name=m.get("model") or self._model,
                input_tokens=u.get("input_tokens") or 0,
                cache_read_tokens=u.get("cache_read_input_tokens") or 0,
                cache_write_tokens=u.get("cache_creation_input_tokens") or 0,
            )
        elif kind == "message_delta" and self._cur:
            self._cur.output_tokens = (ev.get("usage") or {}).get("output_tokens") or self._cur.output_tokens
            self._cur.stop_reason = (ev.get("delta") or {}).get("stop_reason")
        elif kind == "message_stop":
            await self.close("success")

    async def close(self, status: str) -> None:
        cur, self._cur = self._cur, None
        if cur:
            cur.status, cur.duration_ms = status, int((time.monotonic() - self._start) * 1000)
            await self._sink.model_call(cur)


class ClaudeRuntime(AgentRuntime):
    runtime_type = "claude"

    async def run(self, req: RuntimeRequest, sink: EventSink, tools: ToolInvoker) -> RuntimeResult:
        # 每个会话独立目录，不同用户和团队的 SDK 会话文件互不可见
        home = get_settings().claude_data_dir / str(req.conversation_id)
        await asyncio.to_thread((home / "workspace").mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread((home / "config").mkdir, parents=True, exist_ok=True)
        if req.resume_session_id and not await asyncio.to_thread(_session_exists, home, req.resume_session_id):
            req.resume_session_id = None

        async with ModelRelay(req.model) as relay:
            local = replace(req, model=replace(req.model, base_url=relay.url, api_key=relay.token))
            try:
                return await self._run(local, sink, tools, home, req.model.api_key)
            except RuntimeFailure as e:
                # 转发口知道模型服务真正返回了什么，比 SDK 的说法准确
                if e.code == "MODEL_ERROR" and relay.failure:
                    raise RuntimeFailure(relay.failure.full, code=relay.failure.code) from e
                raise

    async def _run(
        self, req: RuntimeRequest, sink: EventSink, tools: ToolInvoker, home: Path, secret: str | None
    ) -> RuntimeResult:
        errors: list[str] = []
        usage = _Usage(req.model.model_name, sink)
        client = ClaudeSDKClient(build_options(req, tools, home, errors.append))
        status = "error"
        try:
            await client.connect()
            await client.query(render_prompt(req))
            result = await self._consume(client, sink, usage, secret)
            status = "success"
            return result
        except asyncio.CancelledError:
            status = "cancelled"
            with contextlib.suppress(Exception):
                async with asyncio.timeout(2):
                    await client.interrupt()
            raise
        except ClaudeSDKError as e:
            detail = scrub(" ".join(errors)[-300:] or str(e)[:300], secret)
            raise RuntimeFailure(f"Claude 运行失败：{detail}", code="MODEL_ERROR") from e
        finally:
            await usage.close(status)
            await client.disconnect()  # 关闭并等待子进程退出

    async def _consume(
        self, client: ClaudeSDKClient, sink: EventSink, usage: _Usage, secret: str | None
    ) -> RuntimeResult:
        last_text = ""
        async for msg in client.receive_response():
            if isinstance(msg, StreamEvent):
                await usage.feed(msg.event)
                delta = msg.event.get("delta") or {}
                if delta.get("type") == "text_delta":
                    await sink.text_delta(delta["text"])
                elif delta.get("type") == "thinking_delta":
                    await sink.thinking()  # 思考内容直接丢弃
            elif isinstance(msg, AssistantMessage):
                # SDK 可能把一条回复拆成多个 AssistantMessage：遇到工具调用，之前的文字就是中间说明
                for b in msg.content:
                    if isinstance(b, TextBlock):
                        last_text += b.text
                    elif isinstance(b, ToolUseBlock) and last_text:
                        await sink.note(last_text)
                        last_text = ""
            elif isinstance(msg, ResultMessage):
                return self._finish(msg, last_text, secret)
        raise RuntimeFailure("Claude 进程提前结束", code="MODEL_ERROR")

    @staticmethod
    def _finish(msg: ResultMessage, text: str, secret: str | None) -> RuntimeResult:
        if msg.subtype == "error_max_turns":
            raise RuntimeFailure("已达到最大轮数，任务没有完成", code="MAX_TURNS")
        if msg.stop_reason == "refusal":
            raise RuntimeFailure("模型拒绝回答", code="MODEL_REFUSED")
        if msg.is_error or msg.subtype != "success":
            detail = scrub(str(msg.result or "; ".join(msg.errors or []) or msg.subtype), secret)
            raise RuntimeFailure(f"Claude 运行失败：{detail}", code="MODEL_ERROR")
        return RuntimeResult(msg.result or text, msg.session_id)


def _session_exists(home: Path, session_id: str) -> bool:
    try:
        uuid.UUID(session_id)
    except ValueError:
        return False
    return any((home / "config" / "projects").glob(f"*/{session_id}.jsonl"))
