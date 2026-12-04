"""Claude 子进程访问模型的本机转发口。每次运行开一个，运行结束就关。

子进程自己连网，平台管不到它连了哪里。所以让它只连这里：
- 子进程只拿到一次性的口令，真正的 API Key 在这里加上
- 只转发到这个模型的地址，只开放两个接口，只能用这个模型
- 请求头按清单放行，子进程不能自己加认证信息
- 出去的连接走 model_http，和其他模型一样检查
"""

import asyncio
import contextlib
import json
import secrets
import socket
from collections.abc import Iterator
from typing import Any

import httpx2
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from app.adapters.model_errors import ModelFailure, classify, from_status
from app.adapters.model_http import NO_KEY, new_http_client

PATHS = ("/v1/messages", "/v1/messages/count_tokens")
_KEEP_REQUEST = {"accept", "accept-encoding", "content-type", "user-agent", "anthropic-version", "anthropic-beta",
                 "anthropic-dangerous-direct-browser-access", "x-app", "x-claude-code-session-id"}  # fmt: skip
_KEEP_RESPONSE = {"content-type", "content-encoding", "request-id", "retry-after"}


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield  # 不接管 Worker 的退出信号


# 这些情况过一会儿可能恢复，值得重试；密钥错、额度不足等重试没有用
_RETRY = {"MODEL_RATE_LIMIT", "MODEL_SERVER", "MODEL_NETWORK", "MODEL_TIMEOUT", "MODEL_DNS"}


def _error(status: int, kind: str, message: str, retry: bool = False) -> JSONResponse:
    body = {"type": "error", "error": {"type": kind, "message": message}}
    return JSONResponse(body, status, {"x-should-retry": "true" if retry else "false"})


class ModelRelay:
    def __init__(self, model: Any):
        self._m = model
        self.token = "relay-" + secrets.token_urlsafe(32)
        self.url = ""
        self.failure: ModelFailure | None = None

    async def __aenter__(self) -> "ModelRelay":
        self._http = new_http_client(self._m.timeout_seconds)
        self._sock = sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        app = Starlette(routes=[Route(p, self._handle, methods=["POST"]) for p in PATHS])
        config = uvicorn.Config(
            app, log_config=None, access_log=False, lifespan="off", timeout_graceful_shutdown=1, ws="none"
        )
        self._server = _Server(config)
        self._task = asyncio.create_task(self._server.serve(sockets=[sock]))
        try:
            while not self._server.started:
                if self._task.done():
                    raise RuntimeError("模型转发口启动失败")
                await asyncio.sleep(0.01)
        except BaseException:  # 启动途中被取消，__aexit__ 不会运行
            await self._close()
            raise
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self._close()

    async def _close(self) -> None:
        self.token = secrets.token_urlsafe(32)  # 旧口令立刻失效
        self._server.should_exit = True
        try:
            await asyncio.wait([self._task], timeout=3)
        finally:
            self._task.cancel()
            for s in getattr(self._server, "servers", []):
                s.close()
            self._sock.close()
            await self._http.aclose()

    async def _handle(self, request: Request) -> Response:
        given = request.headers.get("x-api-key") or request.headers.get("authorization", "").removeprefix("Bearer ")
        if not secrets.compare_digest(given.encode(), self.token.encode()):
            return _error(401, "authentication_error", "invalid relay token")
        body = _parse(await request.body())
        if body is None:
            return _error(400, "invalid_request_error", "invalid request body")
        if not _allowed(body, self._m.model_name):
            return _error(403, "permission_error", "only the configured model is allowed")
        headers = {k: v for k, v in request.headers.items() if k in _KEEP_REQUEST or k.startswith("x-stainless-")}
        headers["x-api-key"] = self._m.api_key or NO_KEY
        query = "?beta=true" if request.query_params.get("beta") == "true" else ""
        # 发出去的就是检查过的内容，防止同一个字段写两遍
        out = self._http.build_request(
            "POST", self._m.base_url + request.url.path + query, headers=headers, content=json.dumps(body).encode()
        )
        try:
            r = await self._http.send(out, stream=True)
        except Exception as e:
            self.failure = classify(e, self._m.api_key)
            status = 403 if self.failure.code.startswith("EGRESS_") else 504
            return _error(status, "api_error", self.failure.text, self.failure.code in _RETRY)
        if r.status_code >= 300:
            return await self._failed(r)
        self.failure = None
        keep = {k: v for k, v in r.headers.items() if k in _KEEP_RESPONSE}
        return StreamingResponse(self._body(r), r.status_code, keep)

    async def _failed(self, r: httpx2.Response) -> Response:
        try:
            text = (await r.aread()).decode("utf-8", "replace")[:2000]
        except httpx2.HTTPError:
            text = ""
        finally:
            await r.aclose()
        self.failure = from_status(r.status_code, _message(text), self._m.api_key)
        # 401 会让 Claude 一直重试换密钥，统一成 403
        status = r.status_code if r.status_code > 401 or r.status_code == 400 else 403
        # 不原样转发，防止供应商把密钥写在错误里
        return _error(status, _kind(text), self.failure.full, self.failure.code in _RETRY)

    async def _body(self, r: httpx2.Response):
        try:
            async for chunk in r.aiter_raw():
                yield chunk
        except httpx2.HTTPError as e:
            self.failure = classify(e, self._m.api_key)
            raise
        finally:
            await r.aclose()


def _parse(raw: bytes) -> dict[str, Any] | None:
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _allowed(body: dict[str, Any], model: str) -> bool:
    """只能用这个模型和平台给的工具。供应商自带的工具、远程 MCP 和备用模型会绕开平台授权。"""
    tools = body.get("tools") or []
    return (
        body.get("model") == model
        and not body.get("mcp_servers")
        and not body.get("fallbacks")
        and isinstance(tools, list)
        and all(isinstance(t, dict) and t.get("type") in (None, "custom") for t in tools)
    )


def _error_field(text: str, name: str) -> str:
    try:
        return str(json.loads(text)["error"][name])
    except (ValueError, KeyError, TypeError):
        return ""


def _message(text: str) -> str:
    return f"{_error_field(text, 'type')} {_error_field(text, 'message')}".strip() or text


def _kind(text: str) -> str:
    return _error_field(text, "type") or "api_error"
