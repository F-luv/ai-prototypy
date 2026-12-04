"""模型中心测试用的假服务：记录收到的请求，并按需要返回各种结果。"""

import json
from contextlib import contextmanager

from conftest import Server
from starlette.responses import JSONResponse, RedirectResponse, Response, StreamingResponse


class Upstream:
    """reply(请求) 返回 Response；返回 None 就转给普通的假模型。"""

    def __init__(self, reply=lambda r: None):
        from devtools.fake_llm import app as llm

        self.llm, self.reply, self.seen = llm, reply, []

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.llm(scope, receive, send)
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if not m.get("more_body"):
                break
        headers = {k.decode(): v.decode() for k, v in scope["headers"]}
        req = {
            "path": scope["path"],
            "query": scope["query_string"].decode(),
            "raw": body.decode(),
            "headers": headers,
            "key": headers.get("x-api-key") or headers.get("authorization", "").removeprefix("Bearer "),
            "body": json.loads(body) if body else {},
        }
        self.seen.append(req)
        sent = False

        async def again():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        r = self.reply(req)
        await (r or self.llm)(scope, again, send)


@contextmanager
def upstream(reply=lambda r: None):
    u = Upstream(reply)
    s = Server(u)
    u.url = s.url
    try:
        yield u
    finally:
        s.stop()


def error(status, message="x", kind="some_error", **extra):
    return JSONResponse({"type": "error", "error": {"type": kind, "message": message, **extra}}, status)


def redirect(url):
    return RedirectResponse(url, 302)


def html():
    return Response("<html>hello</html>", media_type="text/html")


def hang():
    import asyncio

    async def gen():
        yield b": hi\n\n"
        await asyncio.sleep(30)

    return StreamingResponse(gen(), media_type="text/event-stream")


TYPES = {"anthropic": "", "openai": "/v1", "deepseek": "/v1", "openai_compatible": "/v1", "local": "/v1"}


async def provider(admin, url, ptype="openai_compatible", key="sk-test-key-000001", **kw):
    n = (await admin.get("/models/providers"))["total"]
    body = {"name": f"p{n}", "provider_type": ptype, "base_url": url + TYPES[ptype], **kw}
    return await admin.post("/models/providers", body | ({"api_key": key} if key else {}))


async def model(admin, url, ptype="openai_compatible", key="sk-test-key-000001", **kw):
    p = await provider(admin, url, ptype, key)
    name = "claude-opus-5-5" if ptype == "anthropic" else "fake-model"
    body = {"provider_id": p["id"], "name": "m", "model_name": name, "scope": "global"}
    d = await admin.post("/models/deployments", body | kw)
    return p, d


async def check(admin, d):
    return await admin.post(f"/models/deployments/{d['id']}/test")


async def get_model(admin, d):
    return next(
        x for x in (await admin.get("/models/deployments", params={"size": 100}))["items"] if x["id"] == d["id"]
    )
