"""模型连通性测试：用固定的短消息真的调用一次模型，再按需要试一次工具调用。"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.adapters.model_errors import ModelFailure, classify
from app.adapters.model_http import anthropic_client, new_http_client, openai_client, openai_params

log = logging.getLogger("app.model_test")

PROMPT = "ping"
TOOL_PROMPT = "Please call ping"
MAX_TOKENS = 256  # 太小的话，会先思考的模型可能直接报错
_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}


@dataclass
class ConnectivityResult:
    ok: bool
    code: str
    message: str
    latency_ms: int
    # 只记录真的试过的能力。没试出结论的不写
    verified: dict[str, bool] = field(default_factory=dict)


class _BadResponse(ValueError):
    pass


async def test_connection(m: Any, limit: float, *, try_tools: bool) -> ConnectivityResult:
    """m 是 ResolvedModel。limit 是全部请求加起来的总时间。"""
    start = time.monotonic()
    verified: dict[str, bool] = {}

    def done(code: str, message: str) -> ConnectivityResult:
        return ConnectivityResult(code == "OK", code, message, int((time.monotonic() - start) * 1000), verified)

    call = _anthropic if m.api_protocol == "anthropic_messages" else _openai
    try:
        async with new_http_client(limit) as http:
            async with asyncio.timeout(limit):
                await call(http, m, tool=False)
            verified["streaming"] = True
            if try_tools:
                await _probe_tools(call, http, m, limit - (time.monotonic() - start), verified)
    except Exception as e:
        f = _report(e, m)
        return done(f.code, f.text)
    return done("OK", "连接成功")


async def _probe_tools(call: Any, http: Any, m: Any, limit: float, verified: dict[str, bool]) -> None:
    """工具调用试不成不算连接失败。只有明确不支持才记为“不支持”。"""
    try:
        async with asyncio.timeout(max(limit, 1)):
            if await call(http, m, tool=True):
                verified["tools"] = True
    except Exception as e:
        if _report(e, m).code == "MODEL_BAD_REQUEST":
            verified["tools"] = False


def _report(e: Exception, m: Any) -> ModelFailure:
    f = classify(e, m.api_key)
    log.warning("model test failed", extra={"fields": {"code": f.code, "detail": f.detail, "model": m.model_name}})
    return f


async def _openai(http: Any, m: Any, *, tool: bool) -> bool:
    kw: dict[str, Any] = openai_params(m, MAX_TOKENS)
    if tool:
        fn = {"name": "ping", "description": "Reply to ping", "parameters": _SCHEMA}
        kw["tools"] = [{"type": "function", "function": fn}]
    stream = await openai_client(m, http, 0).chat.completions.create(
        model=m.model_name,
        messages=[{"role": "user", "content": TOOL_PROMPT if tool else PROMPT}],
        stream=True,
        **kw,
    )
    seen = called = False
    async with stream:
        async for chunk in stream:
            for c in chunk.choices or []:
                seen = True
                called = called or any(t.function and t.function.name == "ping" for t in c.delta.tool_calls or [])
    if not seen:
        raise _BadResponse("没有收到内容")
    return called


async def _anthropic(http: Any, m: Any, *, tool: bool) -> bool:
    kw: dict[str, Any] = {"max_tokens": min(m.max_output_tokens or MAX_TOKENS, MAX_TOKENS)}
    if tool:
        kw["tools"] = [{"name": "ping", "description": "Reply to ping", "input_schema": _SCHEMA}]
    stream = await anthropic_client(m, http, 0).messages.create(
        model=m.model_name,
        messages=[{"role": "user", "content": TOOL_PROMPT if tool else PROMPT}],
        stream=True,
        **kw,
    )
    seen = called = False
    async with stream:
        async for ev in stream:
            seen = seen or ev.type == "message_start"
            if ev.type == "content_block_start" and ev.content_block.type == "tool_use":
                called = called or ev.content_block.name == "ping"
    if not seen:
        raise _BadResponse("没有收到内容")
    return called
