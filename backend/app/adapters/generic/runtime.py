"""Generic Runtime：OpenAI 兼容接口（OpenAI、DeepSeek、本地模型等）。"""

import asyncio
import json
import time
from typing import Any

import httpx2
import openai

from app.adapters.model_errors import ModelFailure, classify
from app.adapters.model_http import new_http_client, openai_client, openai_params
from app.modules.runtime.base import (
    AgentRuntime,
    EventSink,
    ModelCallInfo,
    RuntimeFailure,
    RuntimeRequest,
    RuntimeResult,
    ToolInvoker,
)


class GenericRuntime(AgentRuntime):
    runtime_type = "generic"

    async def run(self, req: RuntimeRequest, sink: EventSink, tools: ToolInvoker) -> RuntimeResult:
        messages: list[dict[str, Any]] = []
        if req.system_prompt:
            messages.append({"role": "system", "content": req.system_prompt})
        messages += [{"role": t.role, "content": t.content} for t in req.history]
        messages.append({"role": "user", "content": req.user_input})

        async with new_http_client(req.model.timeout_seconds) as http:
            client = openai_client(req.model, http, max_retries=2)
            for _ in range(req.max_turns):
                text, calls = await self._one_turn(client, req, messages, sink)
                if not calls:
                    return RuntimeResult(text)
                if text:
                    await sink.note(text)
                messages.append({"role": "assistant", "content": text or None, "tool_calls": calls})
                # 同一轮的多个工具并行执行，结果按顺序交回
                async with asyncio.TaskGroup() as tg:
                    tasks = [
                        tg.create_task(tools.invoke(c["function"]["name"], _parse_args(c["function"]["arguments"])))
                        for c in calls
                    ]
                for c, t in zip(calls, tasks, strict=True):
                    messages.append({"role": "tool", "tool_call_id": c["id"], "content": t.result().text})
        raise RuntimeFailure(f"已达到最大轮数 {req.max_turns}，任务没有完成", code="MAX_TURNS")

    async def _one_turn(
        self, client: openai.AsyncOpenAI, req: RuntimeRequest, messages: list[dict[str, Any]], sink: EventSink
    ) -> tuple[str, list[dict[str, Any]]]:
        info = ModelCallInfo(model_name=req.model.model_name)
        start = time.monotonic()
        text: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        kwargs: dict[str, Any] = openai_params(req.model)
        seen = False
        if req.tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.exposed_name, "description": t.description, "parameters": t.input_schema},
                }
                for t in req.tools
            ]
        try:
            stream = await client.chat.completions.create(
                model=req.model.model_name,
                messages=messages,  # type: ignore[arg-type]
                stream=True,
                stream_options={"include_usage": True},
                **kwargs,
            )
            async with stream:
                async for chunk in stream:
                    seen = True
                    if chunk.usage:
                        details = chunk.usage.prompt_tokens_details
                        cached = (details.cached_tokens if details else 0) or 0
                        # 与 Claude 口径一致：输入 Token 不含缓存命中的部分
                        info.input_tokens = chunk.usage.prompt_tokens - cached
                        info.output_tokens = chunk.usage.completion_tokens
                        info.cache_read_tokens = cached
                    if not chunk.choices:
                        continue
                    choice = chunk.choices[0]
                    info.stop_reason = choice.finish_reason or info.stop_reason
                    d = choice.delta
                    if d.content:
                        text.append(d.content)
                        await sink.text_delta(d.content)
                    elif getattr(d, "reasoning_content", None) or getattr(d, "reasoning", None):
                        await sink.thinking()  # 推理内容直接丢弃
                    for tc in d.tool_calls or []:
                        c = calls.setdefault(
                            tc.index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
                        )
                        c["id"] = tc.id or c["id"]
                        if tc.function:
                            c["function"]["name"] += tc.function.name or ""
                            c["function"]["arguments"] += tc.function.arguments or ""
            if not seen:
                raise ValueError("没有收到任何内容")
        except asyncio.CancelledError:
            info.status = "cancelled"
            raise
        except (openai.OpenAIError, httpx2.HTTPError, ValueError, TypeError, AttributeError, KeyError) as e:
            f: ModelFailure = classify(e, req.model.api_key)
            info.status, info.error_message = "error", f.full
            raise RuntimeFailure(f.full, code=f.code) from e
        finally:
            info.duration_ms = int((time.monotonic() - start) * 1000)
            await sink.model_call(info)
        body = "".join(text)
        if info.stop_reason == "length" and not body:
            raise RuntimeFailure("模型输出超过长度上限", code="MODEL_LENGTH")
        if info.stop_reason == "content_filter":
            raise RuntimeFailure("模型拒绝回答（内容过滤）", code="MODEL_REFUSED")
        if info.stop_reason == "length":
            return body, []  # 被截断的工具参数不可信，不执行
        return body, [calls[i] for i in sorted(calls)]


def _parse_args(raw: str) -> Any:
    """解析失败时返回原字符串，网关的参数校验会拒绝它并把原因告诉模型。"""
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return raw
