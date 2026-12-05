"""测试用的完整平台：两个团队、两个模型、示例工具、一个 Worker。"""

import asyncio
import json
from dataclasses import dataclass, field

KEY = "sk-fake-key-DO-NOT-LEAK-0001"


@dataclass
class Platform:
    admin: object
    team_a: str
    team_b: str
    routes: dict = field(default_factory=dict)
    tools: dict = field(default_factory=dict)

    async def agent(self, runtime="generic", tools=(), **kw):
        n = len((await self.admin.get("/agents", params={"size": 100}))["items"])
        body = {
            "code": f"agent-{n}",
            "name": f"助手{n}",
            "team_id": self.team_a,
            "runtime_type": runtime,
            "model_route_id": self.routes[runtime],
            "system_prompt": "你是助手",
            "tool_ids": [self.tools[t] for t in tools],
        } | kw
        a = await self.admin.post("/agents", body)
        a["_body"] = {k: v for k, v in body.items() if k not in ("code", "team_id")}
        return a

    async def published(self, runtime="generic", tools=(), **kw):
        """发布并启用。第一次发布后默认是停用的。"""
        a = await self.agent(runtime, tools, **kw)
        a["version"] = await self.admin.post(f"/agents/{a['id']}/publish", {"expected_revision": a["revision"]})
        await self.admin.post(f"/agents/{a['id']}/enable")
        return a


async def build(admin, fake_llm, demo_mcp) -> Platform:
    a = await admin.post("/teams", {"name": "甲队", "code": "team-a"})
    b = await admin.post("/teams", {"name": "乙队", "code": "team-b"})
    p = Platform(admin, a["id"], b["id"])
    for runtime, ptype, url in (("claude", "anthropic", fake_llm.url), ("generic", "deepseek", fake_llm.url + "/v1")):
        prov = await admin.post(
            "/models/providers", {"name": ptype, "provider_type": ptype, "base_url": url, "api_key": KEY}
        )
        d = await admin.post(
            "/models/deployments",
            {
                "provider_id": prov["id"],
                "name": runtime,
                "model_name": "claude-opus-5-5" if runtime == "claude" else "deepseek-chat",
                "scope": "global",
                "capabilities": ["tools", "streaming"],  # 假模型都支持
            },
        )
        r = await admin.post("/models/routes", {"code": runtime, "name": runtime, "deployment_id": d["id"]})
        p.routes[runtime] = r["id"]
    s = await admin.post(
        "/mcp-servers",
        {
            "code": "demo",
            "name": "示例",
            "transport": "streamable_http",
            "url": demo_mcp.url + "/mcp",
            "auth_type": "bearer",
            "auth_secret": "demo-mcp-token-123456",
        },
    )
    await admin.post(f"/mcp-servers/{s['id']}/sync")
    for t in (await admin.get("/tools"))["items"]:
        p.tools[t["tool_name"]] = t["id"]
        await admin.patch(f"/tools/{t['id']}", {"enabled": True, "team_ids": [p.team_a]})
    return p


async def revision(agent_id) -> int:
    """草稿现在的 revision，直接从数据库读，不受调用者权限影响。保存、发布要带上它。"""
    import uuid

    from app.db.session import get_sessionmaker
    from app.modules.agent.models import AgentDefinition

    async with get_sessionmaker()() as s:
        return (await s.get(AgentDefinition, uuid.UUID(agent_id))).revision


async def start(user, agent_id, team_id):
    return (await user.post("/conversations", {"agent_id": agent_id, "team_id": team_id}))["id"]


async def debug_body(conv, text=None) -> dict:
    """发消息、重新执行的请求体。调试会话要和界面一样，带上草稿现在的 revision（2.3.3 起必须带）。"""
    import uuid

    from app.db.session import get_sessionmaker
    from app.modules.conversation.models import Conversation

    body = {} if text is None else {"content": text}
    async with get_sessionmaker()() as s:
        c = await s.get(Conversation, uuid.UUID(conv))
        if c is not None and c.is_test:
            body["expected_revision"] = await revision(str(c.agent_id))
    return body


async def send(user, conv, text):
    return (await user.post(f"/conversations/{conv}/messages", await debug_body(conv, text)))["execution"]["id"]


async def stream(user, eid, until=None, timeout=60):
    """读取 SSE，返回事件列表。until 命中后提前返回。"""
    out, event = [], None
    async with asyncio.timeout(timeout):
        async with user.http.stream("GET", f"/api/v1/executions/{eid}/stream") as r:
            assert r.status_code == 200
            async for line in r.aiter_lines():
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    out.append((event, json.loads(line[6:])))
                    if event == "done" or (until and until(*out[-1])):
                        return out
    return out


async def wait_event(eid, kind, timeout=30):
    # 测试客户端会缓冲整个响应，看不到中间的流，所以直接看 Redis 里的实时事件
    import uuid

    from app.modules.execution.stream import read

    async with asyncio.timeout(timeout):
        while not any(k == kind for _, k, _ in await read(uuid.UUID(eid), "0", 100)):
            await asyncio.sleep(0.1)


async def wait_done(user, eid, timeout=60):
    async with asyncio.timeout(timeout):
        while True:
            e = await user.get(f"/executions/{eid}")
            if e["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
                return e
            await asyncio.sleep(0.1)


async def ask(user, conv, text, timeout=60):
    return await wait_done(user, await send(user, conv, text), timeout)


async def wait_status(user, eid, status, timeout=30):
    async with asyncio.timeout(timeout):
        while (await user.get(f"/executions/{eid}"))["status"] != status:
            await asyncio.sleep(0.1)
