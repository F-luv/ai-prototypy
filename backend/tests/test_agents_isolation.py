import json

import pytest
from platform_kit import KEY, ask, revision, send, start


@pytest.fixture
async def people(plat, as_user):
    return (
        await as_user("alice", "member", plat.team_a, admin=plat.admin),
        await as_user("bob", "member", plat.team_b, admin=plat.admin),
    )


async def test_unauthorized_agent_is_invisible(plat, people):
    alice, bob = people
    a = await plat.published()
    assert [x["id"] for x in await alice.get("/agents/usable")] == [a["id"]]
    assert await bob.get("/agents/usable") == []
    for team in (plat.team_a, plat.team_b):
        await bob.post("/conversations", {"agent_id": a["id"], "team_id": team}, expect=404)
    await bob.get(f"/agents/{a['id']}", expect=403)
    # 授权乙队之后才能用
    body = a["_body"] | {"grant_team_ids": [plat.team_b], "expected_revision": await revision(a["id"])}
    await plat.admin.put(f"/agents/{a['id']}", body)
    await start(bob, a["id"], plat.team_b)


async def test_usable_agent_hides_prompt(plat, people):
    await plat.published(system_prompt="机密提示词")
    assert "机密提示词" not in json.dumps(await people[0].get("/agents/usable"), ensure_ascii=False)


async def test_cross_team_conversation_and_execution(plat, worker, people, as_user):
    alice, bob = people
    carol = await as_user("carol", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    e = await ask(alice, c, "机密内容")
    for other in (bob, carol):  # 外队的人和同队的同事都不行
        await other.get(f"/conversations/{c}/messages", expect=404)
        await other.post(f"/conversations/{c}/messages", {"content": "x"}, expect=404)
        await other.patch(f"/conversations/{c}", {"title": "x"}, expect=404)
        await other.delete(f"/conversations/{c}", expect=404)
        await other.post(f"/conversations/{c}/rerun", expect=404)
        await other.get(f"/conversations/{c}/executions", expect=404)
        for sub in ("", "/events", "/tool-calls", "/model-calls", "/stream"):
            await other.get(f"/executions/{e['id']}{sub}", expect=404)
        await other.post(f"/executions/{e['id']}/cancel", expect=404)
        assert (await other.get("/executions"))["total"] == 0
    # 管理员能看执行过程，但看不到对话内容
    await plat.admin.get(f"/conversations/{c}/messages", expect=404)
    seen = [await plat.admin.get(f"/executions/{e['id']}"), await plat.admin.get(f"/executions/{e['id']}/events")]
    assert "机密内容" not in json.dumps(seen, ensure_ascii=False)


async def test_leaving_team_revokes_access(plat, worker, people):
    alice, _ = people
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    e = await ask(alice, c, "x")
    await plat.admin.delete(f"/teams/{plat.team_a}/members/{alice.user_id}")
    await alice.get(f"/conversations/{c}/messages", expect=404)
    await alice.get(f"/executions/{e['id']}", expect=404)
    assert (await alice.get("/conversations"))["total"] == 0


async def test_leaving_team_while_queued(plat, people):
    from app.modules.execution.executor import ExecutionRunner, claim

    alice, _ = people
    a = await plat.published()
    await send(alice, await start(alice, a["id"], plat.team_a), "x")
    await plat.admin.delete(f"/teams/{plat.team_a}/members/{alice.user_id}")
    e = await claim("w")
    await ExecutionRunner(e, "w").run()
    d = await plat.admin.get(f"/executions/{e.id}")
    assert d["status"] == "FAILED" and d["error_code"] == "FORBIDDEN"


async def test_team_lead_sees_team_executions(plat, worker, people, as_user):
    lead = await as_user("lead", "member", plat.team_a, admin=plat.admin, lead=True)
    a = await plat.published()
    await ask(people[0], await start(people[0], a["id"], plat.team_a), "x")
    assert (await lead.get("/executions"))["total"] == 1
    assert (await people[1].get("/executions"))["total"] == 0


async def test_developer_limited_to_own_team(plat, as_user):
    dev = await as_user("devb", "agent_developer", plat.team_b, admin=plat.admin)
    a = await plat.published()
    assert (await dev.get("/agents"))["total"] == 0
    for method, path, body in (
        ("GET", "", None),
        ("PUT", "", a["_body"] | {"expected_revision": 0}),
        ("DELETE", "", None),
        ("POST", "/publish", {"expected_revision": 0}),
        ("POST", "/disable", None),
        ("GET", "/versions", None),
    ):
        await dev.call(method, f"/agents/{a['id']}{path}", json=body, expect=404)
    await dev.post("/conversations/test", {"agent_id": a["id"]}, expect=404)
    body = a["_body"] | {"code": "devb-1", "team_id": plat.team_b}
    await dev.post("/agents", body | {"team_id": plat.team_a}, expect=404)
    # 乙队没有获得工具授权
    await dev.post("/agents", body | {"tool_ids": [plat.tools["add"]]}, expect=400)
    # 不能把 Agent 塞给别的团队
    await dev.post("/agents", body | {"tool_ids": [], "grant_team_ids": [plat.team_a]}, expect=400)
    await dev.post("/agents", body | {"tool_ids": []})


async def test_lifecycle(plat):
    adm = plat.admin
    a = await plat.agent()
    await adm.post(f"/agents/{a['id']}/disable", expect=400)
    await adm.delete(f"/agents/{a['id']}")
    await adm.get(f"/agents/{a['id']}", expect=404)
    b = await plat.published()
    await adm.delete(f"/agents/{b['id']}", expect=409)
    assert (await adm.post(f"/agents/{b['id']}/disable"))["status"] == "disabled"


async def test_runtime_must_match_model(plat):
    for rt, route in (("claude", "generic"), ("generic", "claude")):
        with pytest.raises(AssertionError, match="运行时与模型不匹配"):
            await plat.agent(rt, model_route_id=plat.routes[route])


async def test_draft_test_run(plat, worker, people):
    a = await plat.agent(system_prompt="草稿")
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    e = await ask(plat.admin, c, "你好")
    assert e["status"] == "COMPLETED", e
    assert await people[0].get("/agents/usable") == [], "测试不等于发布"
    assert await plat.admin.get(f"/agents/{a['id']}/versions") == []
    await people[0].post("/conversations/test", {"agent_id": a["id"]}, expect=403)


async def test_key_never_leaves_backend(plat, worker, people):
    alice, _ = people
    a = await plat.published("claude")
    c = await start(alice, a["id"], plat.team_a)
    e = await ask(alice, c, "boom")
    dump = [e, await alice.get("/agents/usable"), await alice.get(f"/executions/{e['id']}/events")]
    for p in ("/models/providers", "/models/deployments", "/models/routes", "/agents", "/audit-logs", "/mcp-servers"):
        dump.append(await plat.admin.get(p))
    text = json.dumps(dump)
    assert KEY not in text and "demo-mcp-token" not in text
