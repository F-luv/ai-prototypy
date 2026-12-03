"""MCP 会话。连接由一个专门的任务持有，别的任务通过队列发请求。

这样做是因为 MCP SDK 要求在同一个任务里打开和关闭连接。
"""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
from mcp import Client, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

from app.adapters.mcp.launchers import get_launcher
from app.core.egress import check_mcp_url
from app.core.errors import UpstreamError
from app.core.logging import redact

CONNECT_TIMEOUT = 20
# 受控进程管理：限制同时存在的 STDIO 子进程数量
_stdio_slots = asyncio.Semaphore(16)


@dataclass
class McpTarget:
    transport: str
    url: str | None = None
    launcher_key: str | None = None
    headers: dict[str, str] | None = None


@dataclass
class McpTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None


@dataclass
class McpResult:
    text: str
    is_error: bool


def _root_cause(e: BaseException) -> BaseException:
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def _render(content: list[Any], structured: Any) -> str:
    parts = [c.text if c.type == "text" else f"[{c.type} 内容已省略]" for c in content]
    if not parts and structured is not None:
        return str(structured)
    return "\n".join(parts)


class McpSession:
    def __init__(self, target: McpTarget):
        self._target = target
        self._queue: asyncio.Queue[tuple[Callable[[Client], Awaitable[Any]], asyncio.Future[Any]] | None] = (
            asyncio.Queue()
        )
        self._ready: asyncio.Future[None] | None = None
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> "McpSession":
        self._ready = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._serve())
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                await asyncio.shield(self._ready)
        except TimeoutError as e:
            await self._stop(force=True)
            raise UpstreamError("连接 MCP 服务超时") from e
        except BaseException:
            await self._stop(force=True)
            raise
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._stop()

    async def _stop(self, force: bool = False) -> None:
        task = self._task
        if task is None:
            return
        if not force:
            self._queue.put_nowait(None)
            await asyncio.wait([task], timeout=10)
        if not task.done():
            task.cancel()
            await asyncio.wait([task], timeout=10)

    async def _serve(self) -> None:
        if self._ready is None:
            return
        pending: set[asyncio.Task[None]] = set()
        try:
            async with AsyncExitStack() as stack:
                client = await self._open(stack)
                self._ready.set_result(None)
                while (item := await self._queue.get()) is not None:
                    t = asyncio.create_task(self._run_one(client, *item))
                    pending.add(t)
                    t.add_done_callback(pending.discard)
                for t in pending:
                    t.cancel()
        except BaseException as e:
            cause = _root_cause(e)
            if not self._ready.done():
                if isinstance(cause, UpstreamError):
                    self._ready.set_exception(cause)
                else:
                    msg = f"无法连接 MCP 服务：{type(cause).__name__} {redact(str(cause))[:200]}"
                    self._ready.set_exception(UpstreamError(msg))
            if isinstance(e, asyncio.CancelledError):
                raise
        finally:
            for t in list(pending):
                t.cancel()
            while not self._queue.empty():
                if (item := self._queue.get_nowait()) and not item[1].done():
                    item[1].set_exception(UpstreamError("MCP 连接已关闭"))

    async def _open(self, stack: AsyncExitStack) -> Client:
        t = self._target
        if t.transport == "stdio":
            launcher = get_launcher(t.launcher_key or "")
            if not await asyncio.to_thread(Path(launcher.cwd).is_dir):
                raise UpstreamError("启动项的工作目录不存在")
            await stack.enter_async_context(_stdio_slots)
            # SDK 只会继承 PATH、HOME 等少数变量，平台密钥不会传给子进程
            params = StdioServerParameters(
                command=launcher.command, args=launcher.args, env=launcher.env, cwd=launcher.cwd
            )
            transport = stdio_client(params)
        else:
            http = await stack.enter_async_context(
                httpx2.AsyncClient(
                    headers=t.headers or {}, timeout=httpx2.Timeout(30, read=300), follow_redirects=False
                )
            )
            transport = streamable_http_client(check_mcp_url(t.url or ""), http_client=http)
        return await stack.enter_async_context(Client(transport, cache=None))

    @staticmethod
    async def _run_one(client: Client, fn: Callable[[Client], Awaitable[Any]], fut: asyncio.Future[Any]) -> None:
        try:
            result = await fn(client)
            if not fut.done():
                fut.set_result(result)
        except BaseException as e:
            if not fut.done():
                cause = _root_cause(e)
                fut.set_exception(UpstreamError(f"MCP 调用失败：{redact(str(cause))[:300] or type(cause).__name__}"))
            if isinstance(e, asyncio.CancelledError):
                raise

    async def _submit(self, fn: Callable[[Client], Awaitable[Any]]) -> Any:
        if self._task is None or self._task.done():
            raise UpstreamError("MCP 连接已断开")
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._queue.put_nowait((fn, fut))
        await asyncio.wait([fut, self._task], return_when=asyncio.FIRST_COMPLETED)
        if not fut.done():
            raise UpstreamError("MCP 连接已断开")
        return fut.result()

    async def list_tools(self) -> list[McpTool]:
        async def fn(c: Client) -> list[McpTool]:
            out, cursor = [], None
            for _ in range(50):
                page = await c.list_tools(cursor=cursor)
                out += [McpTool(t.name, t.description or "", t.input_schema, t.output_schema) for t in page.tools]
                cursor = page.next_cursor
                if not cursor:
                    break
            return out

        return await self._submit(fn)

    async def call_tool(self, name: str, arguments: dict[str, Any], timeout: float) -> McpResult:  # noqa: ASYNC109
        async def fn(c: Client) -> McpResult:
            r = await c.call_tool(name, arguments, read_timeout_seconds=timeout)
            return McpResult(_render(r.content, r.structured_content), bool(r.is_error))

        return await self._submit(fn)
