"""假的模型服务，只用于测试和演示。同时提供 Anthropic 和 OpenAI 两种接口。

行为由最后一条用户消息决定：
  含 "add A B"     调用名字以 add 结尾的工具
  含 "call NAME"   调用指定名字的工具，不管有没有授权（测试越权）
  含 "slow"        每 0.2 秒吐一个字，共 60 秒（测试取消）
  含 "boom"        返回 400 错误
  其他             回答“第 N 轮：<原文>”，N 是收到的用户发言数（测试多轮）
密钥里含 "bad" 时返回 401。
"""

import asyncio
import json
import re
import uuid

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if b.get("type") == "text")


def _strip(text: str) -> str:
    return re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S).strip()


def plan(user_texts: list[str], tools: list[str], tool_result: str | None):
    """返回 (类型, 内容)。"""
    # 平台把历史写进提示时，只看最后的新消息
    last = user_texts[-1].split("用户的新消息：\n")[-1] if user_texts else ""
    if tool_result is not None:
        return "text", f"工具返回：{tool_result}"
    if "boom" in last:
        return "error", "故意的错误"
    if "slow" in last:
        return "slow", "慢"
    if m := re.search(r"add (-?\d+) (-?\d+)", last):
        name = next((t for t in tools if t.endswith("add")), None)
        if name:
            return "tool", (name, {"a": int(m[1]), "b": int(m[2])})
        return "text", "没有可用的 add 工具"
    if m := re.search(r"call (\w+)", last):
        return "tool", (m[1], {"command": "id", "a": 1, "b": 2})
    return "text", f"第 {len(user_texts)} 轮：{last}"


def _chunks(text: str):
    return [text[i : i + 4] for i in range(0, len(text), 4)]


# ---- Anthropic ----


async def messages(request: Request):
    key = request.headers.get("x-api-key") or request.headers.get("authorization", "")
    if "bad" in key or not key:
        return JSONResponse({"type": "error", "error": {"type": "authentication_error", "message": "invalid key"}}, 401)
    body = await request.json()
    users, result = [], None
    for m in body["messages"]:
        if m["role"] != "user":
            continue
        blocks = m["content"] if isinstance(m["content"], list) else []
        res = [b for b in blocks if b.get("type") == "tool_result"]
        if res:
            result = _text(res[-1].get("content"))
        elif t := _strip(_text(m["content"])):
            users.append(t)
            result = None
    tools = [t["name"] for t in body.get("tools", [])]
    request.app.state.last_tools = tools
    kind, data = plan(users, tools, result)
    if kind == "error":
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": data}}, 400)
    mid, model = f"msg_{uuid.uuid4().hex[:20]}", body["model"]
    if not body.get("stream"):
        return JSONResponse({
            "id": mid, "type": "message", "role": "assistant", "model": model, "stop_sequence": None,
            "stop_reason": "end_turn", "content": [{"type": "text", "text": "pong"}],
            "usage": {"input_tokens": 5, "output_tokens": 1},
        })  # fmt: skip

    async def gen():
        def ev(name, **d):
            return f"event: {name}\ndata: {json.dumps({'type': name, **d})}\n\n"

        yield ev("message_start", message={
            "id": mid, "type": "message", "role": "assistant", "model": model, "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 11, "output_tokens": 1},
        })  # fmt: skip
        stop = "end_turn"
        if kind == "tool":
            stop, (name, args) = "tool_use", data
            yield ev("content_block_start", index=0, content_block={
                "type": "tool_use", "id": f"toolu_{uuid.uuid4().hex[:20]}", "name": name, "input": {}})
            yield ev("content_block_delta", index=0,
                     delta={"type": "input_json_delta", "partial_json": json.dumps(args)})
        else:
            # 先发一段思考，平台绝不能把它展示给用户
            yield ev("content_block_start", index=0, content_block={"type": "thinking", "thinking": "", "signature": ""})
            yield ev("content_block_delta", index=0, delta={"type": "thinking_delta", "thinking": "SECRET-THOUGHT"})
            yield ev("content_block_delta", index=0, delta={"type": "signature_delta", "signature": "c2ln"})
            yield ev("content_block_stop", index=0)
            yield ev("content_block_start", index=1, content_block={"type": "text", "text": ""})
            for c in ["慢"] * 300 if kind == "slow" else _chunks(data):
                yield ev("content_block_delta", index=1, delta={"type": "text_delta", "text": c})
                await asyncio.sleep(0.2 if kind == "slow" else 0.01)
        yield ev("content_block_stop", index=0 if kind == "tool" else 1)
        yield ev("message_delta", delta={"stop_reason": stop, "stop_sequence": None}, usage={"output_tokens": 7})
        yield ev("message_stop")

    return StreamingResponse(gen(), media_type="text/event-stream")


async def count_tokens(request: Request):
    return JSONResponse({"input_tokens": 10})


# ---- OpenAI ----


async def chat(request: Request):
    if "bad" in request.headers.get("authorization", ""):
        return JSONResponse({"error": {"message": "invalid key", "type": "auth"}}, 401)
    body = await request.json()
    users, result = [], None
    for m in body["messages"]:
        if m["role"] == "user":
            users.append(_text(m["content"]))
            result = None
        elif m["role"] == "tool":
            result = _text(m["content"])
    tools = [t["function"]["name"] for t in body.get("tools", [])]
    request.app.state.last_tools = tools
    kind, data = plan(users, tools, result)
    if kind == "error":
        return JSONResponse({"error": {"message": data, "type": "invalid_request_error"}}, 400)
    base = {"id": f"chatcmpl-{uuid.uuid4().hex[:12]}", "created": 0, "model": body["model"]}
    usage = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    if not body.get("stream"):
        return JSONResponse(base | {"object": "chat.completion", "usage": usage, "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "pong"}}]})

    async def gen():
        def ev(delta=None, finish=None, **kw):
            choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]
            return f"data: {json.dumps(base | {'object': 'chat.completion.chunk', 'choices': choices} | kw)}\n\n"

        if kind == "tool":
            name, args = data
            s = json.dumps(args)
            call_id = f"call_{uuid.uuid4().hex[:8]}"
            yield ev({"role": "assistant", "tool_calls": [{"index": 0, "id": call_id, "type": "function",
                      "function": {"name": name, "arguments": s[:3]}}]})
            yield ev({"tool_calls": [{"index": 0, "function": {"arguments": s[3:]}}]})
            yield ev({}, "tool_calls")
        else:
            yield ev({"role": "assistant", "reasoning_content": "SECRET-THOUGHT"})
            for c in ["慢"] * 300 if kind == "slow" else _chunks(data):
                yield ev({"content": c})
                await asyncio.sleep(0.2 if kind == "slow" else 0.01)
            yield ev({}, "stop")
        yield ev(usage=usage)
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


app = Starlette(routes=[
    Route("/v1/messages", messages, methods=["POST"]),
    Route("/v1/messages/count_tokens", count_tokens, methods=["POST"]),
    Route("/v1/chat/completions", chat, methods=["POST"]),
    Route("/health", lambda r: JSONResponse({"ok": True})),
])  # fmt: skip
