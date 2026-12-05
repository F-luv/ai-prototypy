"""2.3.1 Agent 生命周期与安全治理。先写成会失败的缺陷复现测试，再改代码。

都用假模型，不会调用真实模型服务。
"""

import asyncio
import uuid

import pytest
import pytest_asyncio
from platform_kit import KEY, ask, revision, send, start, wait_done
from sqlalchemy import select, text

# ---- 帮手 ----


async def status_of(plat, agent_id):
    return (await plat.admin.get(f"/agents/{agent_id}"))["status"]


async def publish(user, agent_id, expect=200):
    return await user.post(
        f"/agents/{agent_id}/publish", {"expected_revision": await revision(agent_id)}, expect=expect
    )


async def config_of(plat, agent_id, **change):
    """当前草稿的完整配置，改掉其中几项。"""
    a = await plat.admin.get(f"/agents/{agent_id}")
    keys = ("name", "description", "runtime_type", "model_route_id", "system_prompt", "max_turns",
            "permission_policy", "tool_ids", "skill_ids", "grant_team_ids")  # fmt: skip
    return {k: a[k] for k in keys} | {"expected_revision": a["revision"]} | change


async def deployment(plat, name):
    return next(x for x in (await plat.admin.get("/models/deployments"))["items"] if x["name"] == name)


async def new_model(plat, name, *, key=True, scope="global", teams=(), caps=("tools", "streaming")):
    """再建一个 Generic 模型和路由。"""
    # 地址指向本机的假模型，不会连到真实服务
    url = next(x for x in (await plat.admin.get("/models/providers"))["items"] if x["name"] == "deepseek")["base_url"]
    body = {"name": f"p-{name}", "provider_type": "deepseek", "base_url": url}
    if key:
        body["api_key"] = KEY
    p = await plat.admin.post("/models/providers", body)
    d = await plat.admin.post("/models/deployments", {
        "provider_id": p["id"], "name": name, "model_name": f"m-{name}", "capabilities": list(caps),
        "scope": scope, "team_ids": list(teams),
    })  # fmt: skip
    r = await plat.admin.post("/models/routes", {"code": f"r-{name}", "name": name, "deployment_id": d["id"]})
    return d, r


async def run_queued():
    from app.modules.execution.executor import ExecutionRunner, claim

    await ExecutionRunner(await claim("w"), "w").run()


@pytest_asyncio.fixture
async def limited(plat):
    """generic 模型只授权给甲队。"""
    d = await deployment(plat, "generic")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_a]})
    return plat


# ---- 任务 1：生命周期 ----


async def test_first_publish_leaves_agent_disabled(plat, as_user):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.agent()
    v = await publish(plat.admin, a["id"])
    assert v["version_no"] == 1 and await status_of(plat, a["id"]) == "disabled"
    assert a["id"] not in {x["id"] for x in await alice.get("/agents/usable")}
    await alice.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a}, expect=404)
    await plat.admin.post(f"/agents/{a['id']}/enable")
    assert await status_of(plat, a["id"]) == "enabled"


@pytest.mark.parametrize("state", ["disabled", "enabled"])
async def test_publish_never_changes_enabled_state(plat, state):
    a = await plat.published()  # 发布并启用
    if state == "disabled":
        await plat.admin.post(f"/agents/{a['id']}/disable")
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="第二版"))
    v = await publish(plat.admin, a["id"])
    assert v["version_no"] == 2 and await status_of(plat, a["id"]) == state


async def test_archive_blocks_everything_but_reading(plat, as_user, worker):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    assert (await ask(alice, c, "你好"))["status"] == "COMPLETED"
    await plat.admin.post(f"/agents/{a['id']}/archive")
    assert await status_of(plat, a["id"]) == "archived"
    # 用户：历史还能看，不能再发消息、不能新建会话
    assert len(await alice.get(f"/conversations/{c}/messages")) == 2
    r = await alice.post(f"/conversations/{c}/messages", {"content": "还在吗"}, expect=409)
    assert r["code"] == "AGENT_ARCHIVED"
    await alice.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a}, expect=404)
    # 管理：不能编辑、发布、调试、启用、删除
    for method, path, body in (
        ("PUT", f"/agents/{a['id']}", await config_of(plat, a["id"], name="改名")),
        ("POST", f"/agents/{a['id']}/publish", {"expected_revision": await revision(a["id"])}),
        ("POST", f"/agents/{a['id']}/enable", {}),
        ("POST", "/conversations/test", {"agent_id": a["id"]}),
    ):
        r = await plat.admin.call(method, path, json=body, expect=409)
        assert r["code"] == "AGENT_ARCHIVED", path
    await plat.admin.delete(f"/agents/{a['id']}", expect=409)
    # 默认列表不显示，按“已归档”筛选能看到，编码不能被重用
    assert a["id"] not in {x["id"] for x in (await plat.admin.get("/agents"))["items"]}
    assert a["id"] in {x["id"] for x in (await plat.admin.get("/agents", params={"status": "archived"}))["items"]}
    await plat.admin.post("/agents", {**a["_body"], "code": a["code"], "team_id": plat.team_a}, expect=409)
    # 取消归档回到停用，要手动启用
    await plat.admin.post(f"/agents/{a['id']}/unarchive")
    assert await status_of(plat, a["id"]) == "disabled"


async def test_drafts_cannot_be_archived(plat):
    a = await plat.agent()
    r = await plat.admin.post(f"/agents/{a['id']}/archive", expect=409)
    assert "删除" in r["message"]


@pytest.mark.parametrize("revoke", ["left_team", "agent_grant"])
async def test_archived_history_still_needs_current_access(plat, as_user, worker, revoke):
    """归档后的历史只有仍有权限的本人能看，撤权后不能借归档绕过。"""
    bob = await as_user("bob", "member", plat.team_b, admin=plat.admin)
    a = await plat.published(grant_team_ids=[plat.team_b])
    c = await start(bob, a["id"], plat.team_b)
    assert (await ask(bob, c, "你好"))["status"] == "COMPLETED"
    await plat.admin.post(f"/agents/{a['id']}/archive")
    other = await as_user("carol", "member", plat.team_b, admin=plat.admin)
    await other.get(f"/conversations/{c}/messages", expect=404)  # 别人看不到
    if revoke == "left_team":
        await plat.admin.delete(f"/teams/{plat.team_b}/members/{bob.user_id}")
    else:
        # 归档后不能编辑，只能先取消归档、去掉授权、再归档
        await plat.admin.post(f"/agents/{a['id']}/unarchive")
        await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], grant_team_ids=[]))
        await plat.admin.post(f"/agents/{a['id']}/archive")
    await bob.get(f"/conversations/{c}/messages", expect=404)
    assert c not in {x["id"] for x in (await bob.get("/conversations"))["items"]}


# ---- 任务 3：模型与团队授权 ----


async def test_sharing_with_team_without_model_grant_is_refused(limited):
    plat = limited
    r = await plat.admin.post("/agents", {**(await plat.agent())["_body"], "code": "share-b", "team_id": plat.team_a,
                                           "grant_team_ids": [plat.team_b]}, expect=400)  # fmt: skip
    assert r["code"] == "MODEL_NOT_GRANTED"
    a = await plat.agent()
    r = await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], grant_team_ids=[plat.team_b]),
                             expect=400)  # fmt: skip
    assert r["code"] == "MODEL_NOT_GRANTED"


async def test_admin_cannot_bypass_team_model_grant(limited):
    plat = limited
    body = {**(await plat.agent())["_body"], "code": "admin-b", "team_id": plat.team_b}
    r = await plat.admin.post("/agents", body, expect=400)
    assert r["code"] == "MODEL_NOT_GRANTED"


@pytest.mark.parametrize("who", ["draft", "online_version", "archived"])
async def test_route_change_checks_every_affected_team(plat, db, who):
    """换路由时，草稿的归属团队和共享团队都要有新模型的授权。
    2.3.2 起已发布版本锁定了模型，不跟着路由走，所以只剩线上版本用着这条路由时可以换，线上版本仍用原来的模型。"""
    d2, _ = await new_model(plat, "only-a", scope="team", teams=[plat.team_a])
    if who == "draft":
        await plat.agent(team_id=plat.team_b)
    else:
        a = await plat.published(team_id=plat.team_b)
        # 草稿改绑别的路由，只剩线上版本还跟着 generic
        await plat.admin.put(f"/agents/{a['id']}", await config_of(
            plat, a["id"], runtime_type="claude", model_route_id=plat.routes["claude"]))  # fmt: skip
        if who == "archived":
            await plat.admin.post(f"/agents/{a['id']}/archive")
    if who != "draft":
        before = await db.scalar(text("select deployment_id from agent_version_model where version_id = :v"),
                                 {"v": a["version"]["id"]})  # fmt: skip
        await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d2["id"]})
        after = await db.scalar(text("select deployment_id from agent_version_model where version_id = :v"),
                                {"v": a["version"]["id"]})  # fmt: skip
        assert before == after != uuid.UUID(d2["id"]), "线上版本仍用原来的模型"
        return
    r = await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d2["id"]}, expect=409)
    assert r["code"] == "ROUTE_TEAMS_NOT_GRANTED"
    # 不会自动补授权
    assert (await plat.admin.get("/models/deployments", params={"keyword": "only-a"}))["items"][0]["team_ids"] == [
        plat.team_a
    ]


async def test_route_change_allowed_when_all_teams_granted(plat):
    d2, _ = await new_model(plat, "a-and-b", scope="team", teams=[plat.team_a, plat.team_b])
    await plat.published(grant_team_ids=[plat.team_b])
    await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d2["id"]})


# ---- 任务 4：统一检查 ----


async def test_missing_key_can_publish_but_not_enable(plat):
    _, r = await new_model(plat, "nokey", key=False)
    a = await plat.agent(model_route_id=r["id"])
    await publish(plat.admin, a["id"])
    assert await status_of(plat, a["id"]) == "disabled"
    err = await plat.admin.post(f"/agents/{a['id']}/enable", expect=400)
    assert err["code"] == "AGENT_CHECK_FAILED" and "API Key" in err["message"]
    check = await plat.admin.get(f"/agents/{a['id']}/check")
    assert check["draft"]["ok"] and not check["current"]["ok"]


async def test_draft_problem_does_not_affect_online_version(plat, as_user, worker):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], tool_ids=[plat.tools["add"]]))
    await plat.admin.patch(f"/tools/{plat.tools['add']}", {"enabled": False})
    check = await plat.admin.get(f"/agents/{a['id']}/check")
    assert not check["draft"]["ok"] and check["current"]["ok"]
    assert (await publish(plat.admin, a["id"], expect=400))["code"] == "AGENT_CHECK_FAILED"
    c = await start(alice, a["id"], plat.team_a)
    assert (await ask(alice, c, "你好"))["status"] == "COMPLETED"


@pytest.mark.parametrize("problem", ["not_declared", "verified_false"])
async def test_tools_need_tool_capable_model(plat, db, problem):
    d = await deployment(plat, "generic")
    if problem == "not_declared":
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"capabilities": ["streaming"]})
    else:
        await mark_verified(db, d["id"], {"tools": False})
    a = await plat.agent(tools=["add"])
    err = await publish(plat.admin, a["id"], expect=400)
    assert err["code"] == "AGENT_CHECK_FAILED" and "工具" in err["message"]
    # 不用工具的策略可以发布
    b = await plat.agent(tools=["add"], permission_policy="no_tools")
    await publish(plat.admin, b["id"])


async def test_enable_rechecks_capabilities_of_current_version(plat):
    a = await plat.agent(tools=["add"])
    await publish(plat.admin, a["id"])
    d = await deployment(plat, "generic")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"capabilities": []})
    err = await plat.admin.post(f"/agents/{a['id']}/enable", expect=400)
    assert err["code"] == "AGENT_CHECK_FAILED"


async def mark_verified(db, deployment_id, verified):
    """假装刚测过连接，结果写进数据库。"""
    from app.modules.model.models import ModelCredential, ModelDeployment, ModelProvider
    from app.modules.model.service import _fingerprint

    d = await db.get(ModelDeployment, uuid.UUID(deployment_id))
    p = await db.get(ModelProvider, d.provider_id)
    c = await db.scalar(select(ModelCredential.ciphertext).where(ModelCredential.provider_id == p.id))
    d.last_test_ok, d.verified_capabilities, d.last_test_fingerprint = True, verified, _fingerprint(p, d, c)
    await db.commit()


# ---- 任务 5：删除保护 ----


async def server_id(plat):
    return (await plat.admin.get("/mcp-servers"))["items"][0]["id"]


@pytest.mark.parametrize("where", ["draft", "online_version"])
async def test_mcp_server_in_use_cannot_be_deleted(plat, where):
    a = await plat.published(tools=["add"])
    if where == "online_version":
        await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], tool_ids=[]))
    r = await plat.admin.delete(f"/mcp-servers/{await server_id(plat)}", expect=409)
    assert r["code"] == "RESOURCE_IN_USE" and a["name"] in r["message"]


async def test_history_only_does_not_block_deletion(plat):
    a = await plat.published(tools=["add"])
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], tool_ids=[]))
    await publish(plat.admin, a["id"])  # v2 不用工具，v1 只是历史
    await plat.admin.delete(f"/mcp-servers/{await server_id(plat)}")
    versions = await plat.admin.get(f"/agents/{a['id']}/versions")
    assert versions[-1]["tools"][0]["tool_name"] == "add", "历史版本的快照保留"


async def test_skill_in_use_cannot_be_deleted_and_names_stay_private(plat, as_user):
    s = await plat.admin.post("/skills", {"code": "s1", "name": "写作", "scope": "global", "instructions": "简短"})
    a = await plat.agent(skill_ids=[s["id"]])
    await plat.admin.post("/roles", {"code": "skill_keeper", "name": "Skill 管理", "permissions": ["skill:manage"]})
    keeper = await as_user("keeper", "skill_keeper", plat.team_b, admin=plat.admin)
    r = await keeper.delete(f"/skills/{s['id']}", expect=409)
    assert r["code"] == "RESOURCE_IN_USE" and a["name"] not in r["message"] and "看不到" in r["message"]
    assert a["name"] not in str(r.get("details")) and plat.team_a not in str(r.get("details"))
    r = await plat.admin.delete(f"/skills/{s['id']}", expect=409)
    assert a["name"] in r["message"]


# ---- 任务 6：排队任务 ----


@pytest.mark.parametrize(
    ("change", "code"),
    [("user_disabled", "FORBIDDEN"), ("left_team", "FORBIDDEN"), ("agent_grant", "AGENT_NOT_GRANTED"),
     ("disabled", "AGENT_DISABLED"), ("archived", "AGENT_DISABLED"), ("model_grant", "MODEL_NOT_GRANTED")],
)  # fmt: skip
async def test_queued_task_never_calls_model_after_access_lost(plat, as_user, change, code):
    bob = await as_user("bob", "member", plat.team_b, admin=plat.admin)
    a = await plat.published(grant_team_ids=[plat.team_b])
    eid = await send(bob, await start(bob, a["id"], plat.team_b), "你好")
    if change == "user_disabled":
        await plat.admin.patch(f"/users/{bob.user_id}", {"status": "disabled"})
    elif change == "left_team":
        await plat.admin.delete(f"/teams/{plat.team_b}/members/{bob.user_id}")
    elif change == "agent_grant":
        await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], grant_team_ids=[]))
    elif change == "model_grant":
        d = await deployment(plat, "generic")
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_a]})
    else:
        await plat.admin.post(f"/agents/{a['id']}/{change[:-1] if change == 'disabled' else 'archive'}")
    await run_queued()
    e = await wait_done(plat.admin, eid)
    assert (e["status"], e["error_code"]) == ("FAILED", code)
    assert await plat.admin.get(f"/executions/{eid}/model-calls") == [], "不能调用模型"


async def test_queued_test_run_stops_when_agent_archived(plat):
    a = await plat.agent()
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    eid = await send(plat.admin, c, "你好")
    await publish(plat.admin, a["id"])
    await plat.admin.post(f"/agents/{a['id']}/archive")
    await run_queued()
    e = await wait_done(plat.admin, eid)
    assert (e["status"], e["error_code"]) == ("FAILED", "AGENT_DISABLED")
    assert await plat.admin.get(f"/executions/{eid}/model-calls") == []


# ---- 任务 8：审计 ----


async def test_audit_records_lifecycle_and_changed_fields(plat, db):
    a = await plat.published()
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="新的机密提示词",
                                                               grant_team_ids=[plat.team_b]))  # fmt: skip
    for step in ("disable", "enable", "archive", "unarchive"):
        await plat.admin.post(f"/agents/{a['id']}/{step}")
    rows = (await db.execute(text(
        "select action, detail from audit_log where resource_id = :id order by created_at"), {"id": a["id"]})).all()  # fmt: skip
    actions = [r[0] for r in rows]
    for want in ("agent.publish", "agent.enable", "agent.update", "agent.disable", "agent.archive", "agent.unarchive"):
        assert want in actions
    update = next(d for act, d in rows if act == "agent.update")
    assert update["fields"] == ["grant_team_ids", "system_prompt"] and update["grants_added"] == [plat.team_b]
    assert "新的机密提示词" not in str(rows)


# ---- 任务 3、5：并发 ----


async def raw():
    import asyncpg
    from conftest import BASE

    return await asyncpg.connect(BASE.replace("+asyncpg", "") + "/aap_test")


async def test_agent_save_waits_for_route_change_and_sees_new_model(plat):
    """改路由的人先锁住路由并换了模型，这时保存 Agent 要等它结束，再按新模型检查授权。"""
    d2, _ = await new_model(plat, "only-a2", scope="team", teams=[plat.team_a])
    body = {**(await plat.agent())["_body"], "code": "race-b", "team_id": plat.team_b}
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        route = uuid.UUID(plat.routes["generic"])
        await conn.execute("select id from model_route where id = $1 for update", route)
        await conn.execute("update model_route set deployment_id = $1 where id = $2", uuid.UUID(d2["id"]), route)
        save = asyncio.create_task(plat.admin.post("/agents", body, expect=400))
        await asyncio.sleep(0.5)
        assert not save.done(), "保存要等路由修改结束"
        await tx.commit()
        assert (await save)["code"] == "MODEL_NOT_GRANTED"
    finally:
        await conn.close()


async def test_mcp_delete_waits_for_binding_in_progress(plat):
    """有人正在把工具绑到 Agent 上（锁住了工具），删除 MCP 服务要等它提交，再按新的绑定判断。"""
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        tool = uuid.UUID(plat.tools["add"])
        await conn.execute("select id from tool_definition where id = $1 for share", tool)
        delete = asyncio.create_task(plat.admin.delete(f"/mcp-servers/{await server_id(plat)}", expect=409))
        await asyncio.sleep(0.5)
        assert not delete.done(), "删除要等正在进行的绑定结束"
        agent = uuid.uuid4()
        await conn.execute(
            """insert into agent_definition (id, team_id, code, name, description, runtime_type, system_prompt,
               max_turns, permission_policy, status) values ($1, $2, 'race', '并发绑定', '', 'generic', '', 10,
               'tool_default', 'draft')""",
            agent, uuid.UUID(plat.team_a),
        )  # fmt: skip
        await conn.execute(
            "insert into agent_tool_binding (id, agent_id, tool_id) values ($1, $2, $3)", uuid.uuid4(), agent, tool
        )
        await tx.commit()
        assert (await delete)["code"] == "RESOURCE_IN_USE"
    finally:
        await conn.close()


# ---- 迁移 0007：升级、拒绝有损降级、旧数据兼容 ----

OLD_DATA = """
INSERT INTO sys_organization (id, name, code, description) VALUES ('00000000-0000-0000-0000-000000000001', '企业', 'org', '');
INSERT INTO sys_team (id, organization_id, name, code, description, status)
    VALUES ('00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000001', '甲队', 'a', '', 'active');
INSERT INTO model_provider (id, name, provider_type, api_protocol, base_url, status)
    VALUES ('00000000-0000-0000-0000-000000000003', 'p', 'deepseek', 'openai_chat', 'https://api.deepseek.com', 'enabled');
INSERT INTO model_credential (id, provider_id, ciphertext, masked)
    VALUES (gen_random_uuid(), '00000000-0000-0000-0000-000000000003', 'gAAAA-old-ciphertext', '****0001');
INSERT INTO model_deployment (id, provider_id, name, model_name, model_type, capabilities, status, scope)
    VALUES ('00000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-000000000003', 'm', 'deepseek-chat',
            'chat', '["tools"]', 'enabled', 'global');
INSERT INTO model_route (id, code, name, deployment_id, is_default, status)
    VALUES ('00000000-0000-0000-0000-000000000005', 'r', 'r', '00000000-0000-0000-0000-000000000004', false, 'enabled');
"""


async def test_migration_0007_upgrade_and_guarded_downgrade():
    import os
    import subprocess
    import sys

    import asyncpg
    from conftest import BACKEND, BASE

    root, name = BASE.replace("+asyncpg", ""), "aap_test_mig7"
    conn = await asyncpg.connect(root + "/postgres")
    await conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    await conn.execute(f"CREATE DATABASE {name}")

    def alembic(*args):
        env = os.environ | {"AAP_DATABASE_URL": f"{BASE}/{name}"}
        cmd = [sys.executable, "-m", "alembic", *args]
        return subprocess.run(cmd, cwd=BACKEND, env=env, capture_output=True, text=True)

    async def agent(mig, code, status, published):
        a = await mig.fetchval(
            """INSERT INTO agent_definition (id, team_id, code, name, description, runtime_type, system_prompt,
               max_turns, permission_policy, status) VALUES (gen_random_uuid(),
               '00000000-0000-0000-0000-000000000002', $1, $1, '', 'generic', '', 10, 'tool_default', $2) RETURNING id""",
            code, status,
        )  # fmt: skip
        if published:
            v = await mig.fetchval(
                """INSERT INTO agent_version (id, agent_id, kind, version_no, runtime_type, model_route_id,
                   system_prompt, max_turns, permission_policy, tools, skills, release_note)
                   VALUES (gen_random_uuid(), $1, 'published', 1, 'generic', '00000000-0000-0000-0000-000000000005',
                   '机密提示词', 10, 'tool_default', '[]', '[]', '') RETURNING id""",
                a,
            )  # fmt: skip
            await mig.execute("UPDATE agent_definition SET current_version_id = $1 WHERE id = $2", v, a)
        return a

    async def frozen(mig):
        """不该被迁移改动的东西：版本、凭据、触发器。"""
        versions = await mig.fetchval("SELECT md5(string_agg(t::text, ',' ORDER BY id)) FROM agent_version t")
        cred = await mig.fetchval("SELECT ciphertext FROM model_credential")
        trigger = await mig.fetchval("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_agent_version_immutable'")
        return versions, cred, trigger

    async def statuses(mig):
        return dict(await mig.fetch("SELECT code, status FROM agent_definition"))

    try:
        assert alembic("upgrade", "0006").returncode == 0
        mig = await asyncpg.connect(f"{root}/{name}")
        await mig.execute(OLD_DATA)
        for code, status, published in (("on", "published", True), ("off", "disabled", True),
                                         ("draft", "draft", False), ("gone", "deleted", False)):  # fmt: skip
            await agent(mig, code, status, published)
        # 矛盾的数据：标成已发布却没有版本。升级要停下，不能猜着改
        bad = await agent(mig, "bad", "published", False)
        r = alembic("upgrade", "0007")
        assert r.returncode != 0 and "可用或停用却没有线上版本" in r.stderr
        assert await mig.fetchval("SELECT version_num FROM alembic_version") == "0006"
        await mig.execute("DELETE FROM agent_definition WHERE id = $1", bad)
        before = await frozen(mig)

        # 迁移在一个事务里：做到最后一步才失败，前面加的列、改的状态、建的约束也全部撤回
        last = "ck_agent_definition_archived_fields"
        await mig.execute(f"ALTER TABLE agent_definition ADD CONSTRAINT {last} CHECK (true)")
        r = alembic("upgrade", "0007")
        assert r.returncode != 0 and last in r.stderr
        assert await mig.fetchval("SELECT version_num FROM alembic_version") == "0006"
        assert await mig.fetchval(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'agent_definition' "
            "AND column_name in ('archived_at', 'archived_by')") == 0  # fmt: skip
        assert await mig.fetchval(
            "SELECT count(*) FROM pg_constraint WHERE conname like 'ck_agent_definition_%'") == 1  # fmt: skip
        assert (await statuses(mig))["on"] == "published" and await frozen(mig) == before
        await mig.execute(f"ALTER TABLE agent_definition DROP CONSTRAINT {last}")

        assert alembic("upgrade", "0007").returncode == 0
        # 升级前能用的仍然能用，其他不变
        assert await statuses(mig) == {"on": "enabled", "off": "disabled", "draft": "draft", "gone": "deleted"}
        assert await frozen(mig) == before and before[2] == 1
        # 每条新约束都单独试：错误的值被挡住，而且是被那一条约束挡住
        for ck, sql in (
            ("status", "UPDATE agent_definition SET status = 'published' WHERE code = 'on'"),
            ("runtime_type", "UPDATE agent_definition SET runtime_type = 'other' WHERE code = 'on'"),
            ("permission_policy", "UPDATE agent_definition SET permission_policy = 'all' WHERE code = 'on'"),
            ("version_matches_status", "UPDATE agent_definition SET status = 'enabled' WHERE code = 'draft'"),
            ("version_matches_status", "UPDATE agent_definition SET status = 'draft' WHERE code = 'on'"),
            ("version_matches_status", "UPDATE agent_definition SET current_version_id = NULL WHERE code = 'off'"),
            ("archived_fields", "UPDATE agent_definition SET status = 'archived' WHERE code = 'on'"),
            ("archived_fields", "UPDATE agent_definition SET archived_at = now() WHERE code = 'on'"),
        ):
            with pytest.raises(asyncpg.CheckViolationError) as e:
                await mig.execute(sql)
            assert e.value.constraint_name == f"ck_agent_definition_{ck}", sql

        # 没有归档的 Agent 时可以回退，回退后和升级前一样
        assert alembic("downgrade", "0006").returncode == 0
        assert (await statuses(mig))["on"] == "published" and await frozen(mig) == before
        assert alembic("upgrade", "0007").returncode == 0

        # 有归档的 Agent 时拒绝回退，数据不动
        await mig.execute("UPDATE agent_definition SET status = 'archived', archived_at = now() WHERE code = 'off'")
        r = alembic("downgrade", "0006")
        assert r.returncode != 0 and "有 1 个已归档的 Agent" in r.stderr
        assert await mig.fetchval("SELECT version_num FROM alembic_version") == "0007"
        assert (await statuses(mig))["off"] == "archived" and await frozen(mig) == before
        await mig.close()
    finally:
        await conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await conn.close()


async def test_binding_waits_for_mcp_delete_and_gets_clear_error(plat):
    """有人正在删 MCP 服务（还没提交），这时保存用它工具的 Agent 要等，删完后给出清楚的“工具不可用”，
    而不是外键冲突的笼统报错。"""
    body = {**(await plat.agent())["_body"], "code": "race-tool", "team_id": plat.team_a,
            "tool_ids": [plat.tools["add"]]}  # fmt: skip
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        await conn.execute("delete from mcp_server where id = $1", uuid.UUID(await server_id(plat)))
        save = asyncio.create_task(plat.admin.post("/agents", body, expect=400))
        await asyncio.sleep(0.5)
        assert not save.done(), "保存要等删除结束"
        await tx.commit()
        r = await save
        assert r["code"] == "BAD_REQUEST" and "工具" in r["message"]
    finally:
        await conn.close()
