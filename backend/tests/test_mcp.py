import json

import pytest
from sqlalchemy import select

from app.adapters.mcp.session import McpSession, McpTarget
from app.core.errors import AppError
from app.modules.capability.models import ToolDefinition

TOKEN = "demo-mcp-token-123456"


async def add_http_server(admin, demo_mcp, secret=TOKEN):
    return await admin.post(
        "/mcp-servers",
        {
            "code": "demo",
            "name": "示例",
            "transport": "streamable_http",
            "url": demo_mcp.url + "/mcp",
            "auth_type": "bearer",
            "auth_secret": secret,
        },
    )


async def test_http_register_test_sync(admin, demo_mcp):
    s = await add_http_server(admin, demo_mcp)
    assert s["auth_masked"] == "****3456" and TOKEN not in json.dumps(s)
    r = await admin.post(f"/mcp-servers/{s['id']}/test")
    assert r["ok"], r
    assert (await admin.post(f"/mcp-servers/{s['id']}/sync"))["added"] == 5
    tools = (await admin.get("/tools"))["items"]
    add = next(t for t in tools if t["tool_name"] == "add")
    assert add["enabled"] is False, "新工具必须默认停用"
    assert add["input_schema"]["required"] == ["a", "b"] and add["server_code"] == "demo"
    # 再次同步不重复
    assert (await admin.post(f"/mcp-servers/{s['id']}/sync"))["added"] == 0


async def test_http_wrong_token_is_reported(admin, demo_mcp):
    s = await add_http_server(admin, demo_mcp, "wrong-token-000000")
    r = await admin.post(f"/mcp-servers/{s['id']}/test")
    assert r["ok"] is False and "wrong-token" not in r["message"]
    assert (await admin.get("/mcp-servers"))["items"][0]["health"] == "unhealthy"


async def test_stdio_via_launcher_only(admin):
    base = {"code": "local", "name": "本地", "transport": "stdio"}
    await admin.post("/mcp-servers", base | {"launcher_key": "nope"}, expect=400)
    for bad in ({"command": "/bin/sh"}, {"args": ["-c", "id"]}, {"env": {}}, {"cwd": "/"}):
        await admin.post("/mcp-servers", base | {"launcher_key": "demo"} | bad, expect=422)
    launchers = await admin.get("/mcp-servers/launchers")
    assert launchers == [{"key": "demo", "description": "测试用"}]
    s = await admin.post("/mcp-servers", base | {"launcher_key": "demo"})
    assert (await admin.post(f"/mcp-servers/{s['id']}/sync"))["added"] == 5


async def test_stdio_child_cannot_see_platform_secrets():
    async with McpSession(McpTarget("stdio", launcher_key="demo")) as s:
        names = (await s.call_tool("env_names", {}, 10)).text.split(",")
    assert "DEMO_FLAG" in names
    assert not [n for n in names if n.startswith("AAP_")]


async def test_session_call_and_errors():
    async with McpSession(McpTarget("stdio", launcher_key="demo")) as s:
        assert (await s.call_tool("add", {"a": 2, "b": 3}, 10)).text == "5"
        assert (await s.call_tool("fail", {}, 10)).is_error
        with pytest.raises(AppError):
            await s.call_tool("wait", {"seconds": 30}, 0.5)
        assert (await s.call_tool("echo", {"text": "还活着"}, 10)).text == "还活着"


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest", "https://evil.com/mcp"])
async def test_mcp_egress(admin, url):
    await admin.post(
        "/mcp-servers", {"code": "x1", "name": "x", "transport": "streamable_http", "url": url}, expect=400
    )


async def test_changed_tool_is_disabled_again(admin, demo_mcp, db):
    s = await add_http_server(admin, demo_mcp)
    await admin.post(f"/mcp-servers/{s['id']}/sync")
    t = await db.scalar(select(ToolDefinition).where(ToolDefinition.tool_name == "add"))
    t.enabled, t.description = True, "旧说明"
    await db.commit()
    assert (await admin.post(f"/mcp-servers/{s['id']}/sync"))["updated"] == 1
    await db.refresh(t)
    assert t.enabled is False


async def test_members_cannot_manage_mcp(as_user):
    u = await as_user("dev1", "agent_developer")
    for p in ("/mcp-servers", "/tools", "/mcp-servers/launchers"):
        await u.get(p, expect=403)


async def test_tool_options_follow_team_grants(admin, as_user, demo_mcp):
    a = await admin.post("/teams", {"name": "甲", "code": "ta"})
    b = await admin.post("/teams", {"name": "乙", "code": "tb"})
    dev = await as_user("dev1", "agent_developer", a["id"], admin=admin)
    s = await add_http_server(admin, demo_mcp)
    await admin.post(f"/mcp-servers/{s['id']}/sync")
    tools = {t["tool_name"]: t["id"] for t in (await admin.get("/tools"))["items"]}
    await admin.patch(f"/tools/{tools['add']}", {"enabled": True, "team_ids": [a["id"]]})
    await admin.patch(f"/tools/{tools['echo']}", {"enabled": True, "team_ids": [b["id"]]})
    names = [t["tool_name"] for t in await dev.get("/tools/options", params={"team_id": a["id"]})]
    assert names == ["add"]
    await dev.get("/tools/options", params={"team_id": b["id"]}, expect=404)


async def test_skill_versions(admin):
    s = await admin.post("/skills", {"code": "sk", "name": "礼貌", "instructions": "要礼貌", "scope": "global"})
    s = await admin.patch(f"/skills/{s['id']}", {"instructions": "要非常礼貌"})
    assert s["version_no"] == 2
    s = await admin.patch(f"/skills/{s['id']}", {"name": "礼貌 2"})
    assert s["version_no"] == 2
