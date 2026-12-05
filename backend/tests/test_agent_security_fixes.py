"""2.3.1 安全整改（P0-001 到 P0-004）。先写成会失败的缺陷复现测试，再改代码。

都用假模型和假密钥，不会连到真实模型服务。
"""

import asyncio
import uuid

import pytest
from platform_kit import KEY, ask, debug_body, send, start, wait_done
from sqlalchemy import text
from test_agent_lifecycle import config_of, deployment, new_model, publish, raw, status_of

# ---- 帮手 ----


async def set_roles(plat, user, *codes):
    roles = {r["code"]: r["id"] for r in await plat.admin.get("/roles")}
    await plat.admin.patch(f"/users/{user.user_id}", {"role_ids": [roles[c] for c in codes]})


def brief(r):
    return r["code"], r["message"]


async def run_queued():
    from app.modules.execution.executor import ExecutionRunner, claim

    await ExecutionRunner(await claim("w"), "w").run()


@pytest.fixture
def started(monkeypatch):
    """记下 Runtime 有没有启动。没启动就不可能发出模型请求，也不可能调用工具。"""
    from app.modules.execution import executor

    seen, real = [], executor.get_runtime

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        async def run(self, req, recorder, gateway):
            seen.append(req.execution_id)
            return await self.inner.run(req, recorder, gateway)

    monkeypatch.setattr(executor, "get_runtime", lambda kind: Spy(real(kind)))
    return seen


async def version_count(db, agent_id):
    return await db.scalar(
        text("select count(*) from agent_version where agent_id = :a and kind = 'published'"), {"a": agent_id}
    )


async def current_version(db, agent_id):
    return str(await db.scalar(text("select current_version_id from agent_definition where id = :a"), {"a": agent_id}))


# ---- P0-001：调试权限 ----


async def test_debug_needs_object_level_manage_and_hides_existence(plat, as_user):
    """调试只给能管理这个 Agent 的人：归属团队里的开发者，或平台管理员。
    其他人看到的结果，和 Agent 根本不存在时一模一样。"""
    a = await plat.agent(grant_team_ids=[plat.team_b])  # 共享给乙队使用
    member_a = await as_user("ma", "member", plat.team_a, admin=plat.admin)
    dev_b = await as_user("db", "agent_developer", plat.team_b, admin=plat.admin)  # 共享团队的开发者
    dev_a = await as_user("da", "agent_developer", plat.team_a, admin=plat.admin)
    ghost = str(uuid.uuid4())

    # 归属团队的普通成员：没有开发权限，不管 Agent 存不存在，都是同一个 403
    real = await member_a.post("/conversations/test", {"agent_id": a["id"]}, expect=403)
    fake = await member_a.post("/conversations/test", {"agent_id": ghost}, expect=403)
    assert brief(real) == brief(fake)

    # 别的团队的开发者（包括被共享的团队）：和不存在一模一样，看不到配置和提示词
    for method, path, body in (
        ("POST", "/conversations/test", {"agent_id": "{id}"}),
        ("GET", "/agents/{id}", None),
        ("GET", "/agents/{id}/check", None),
        ("GET", "/agents/{id}/versions", None),
        ("POST", "/agents/{id}/publish", {"expected_revision": 0}),
    ):

        def fill(x, i):
            return x.replace("{id}", i) if isinstance(x, str) else x and {k: fill(v, i) for k, v in x.items()}

        real = await dev_b.call(method, fill(path, a["id"]), json=fill(body, a["id"]), expect=404)
        fake = await dev_b.call(method, fill(path, ghost), json=fill(body, ghost), expect=404)
        assert brief(real) == brief(fake), path
        assert "你是助手" not in str(real)

    # 共享团队的人照常能用线上版本以外的东西都没有；归属团队的开发者可以调试
    await dev_a.post("/conversations/test", {"agent_id": a["id"]})


@pytest.mark.parametrize("revoke", ["role", "left_team"])
async def test_debug_follow_up_checks_permission_again(plat, as_user, revoke):
    """调试会话建好以后，每次发消息、重新执行都要重新确认调试权限。"""
    dev = await as_user("da", "agent_developer", plat.team_a, admin=plat.admin)
    a = await plat.agent()
    c = (await dev.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    await send(dev, c, "你好")
    await run_queued()
    if revoke == "role":
        await set_roles(plat, dev, "member")
        expect = 403
    else:
        await plat.admin.delete(f"/teams/{plat.team_a}/members/{dev.user_id}")
        expect = 404
    await dev.post(f"/conversations/{c}/messages", await debug_body(c, "再来"), expect=expect)
    await dev.post(f"/conversations/{c}/rerun", await debug_body(c), expect=expect)


@pytest.mark.parametrize("problem", ["model_grant", "tool_grant"])
async def test_admin_debug_follows_owning_team_policy(plat, problem):
    """管理员调试别的团队的 Agent，也要按归属团队的模型授权和工具授权来，不能绕过。"""
    a = await plat.agent(tools=["add"])
    if problem == "model_grant":
        d = await deployment(plat, "generic")
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_b]})
    else:
        await plat.admin.patch(f"/tools/{plat.tools['add']}", {"team_ids": [plat.team_b]})
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    r = await plat.admin.post(f"/conversations/{c}/messages", await debug_body(c, "你好"), expect=400)
    want = {"model_grant": "MODEL_NOT_GRANTED", "tool_grant": "TOOL_UNUSABLE"}[problem]
    assert r["code"] == "AGENT_CHECK_FAILED" and want in {e["code"] for e in r["details"]["errors"]}


async def test_debug_needs_a_key(plat):
    """调试要真的调用模型，模型没有 API Key 时拒绝，管理员也一样。"""
    _, r = await new_model(plat, "nokey", key=False)
    a = await plat.agent(model_route_id=r["id"])
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    err = await plat.admin.post(f"/conversations/{c}/messages", await debug_body(c, "你好"), expect=400)
    assert "MODEL_NO_CREDENTIAL" in {e["code"] for e in err["details"]["errors"]}


# ---- P0-002：跨团队信息 ----


async def test_resource_in_use_names_agents_only_to_their_managers(plat, as_user):
    """删除被占用的资源时，只有能管理那个 Agent 的人看得到它是谁。
    同团队但不能管理 Agent 的人、别的团队的人，只看到通用提示：没有名字、编号、编码，也没有数量。"""
    perms = ["skill:manage", "mcp:manage"]
    await plat.admin.post("/roles", {"code": "keeper", "name": "资源管理", "permissions": perms})
    await plat.admin.post("/roles", {"code": "keeper_dev", "name": "资源管理加开发",
                                     "permissions": [*perms, "agent:manage", "agent:use"]})  # fmt: skip
    s = await plat.admin.post("/skills", {"code": "s1", "name": "写作", "scope": "global", "instructions": "简短"})
    mine = await plat.agent(skill_ids=[s["id"]])
    theirs = await plat.agent(skill_ids=[s["id"]], team_id=plat.team_b)
    secret = lambda x: [x["name"], x["id"], x["code"]]  # noqa: E731

    keeper = await as_user("ka", "keeper", plat.team_a, admin=plat.admin)  # 甲队成员，但不能管理 Agent
    r = await keeper.delete(f"/skills/{s['id']}", expect=409)
    assert r["code"] == "RESOURCE_IN_USE"
    assert not any(x in str(r) for x in secret(mine) + secret(theirs))
    assert not any(ch.isdigit() for ch in r["message"]), "不给数量"

    dev = await as_user("kd", "keeper_dev", plat.team_a, admin=plat.admin)  # 能管理甲队的 Agent
    r = await dev.delete(f"/skills/{s['id']}", expect=409)
    assert mine["name"] in r["message"] and [x["id"] for x in r["details"]["agents"]] == [mine["id"]]
    assert not any(x in str(r) for x in secret(theirs)) and "其他" in r["message"]
    assert "1 个" not in r["message"].split(mine["name"])[-1], "看不到的那部分不给数量"

    r = await plat.admin.delete(f"/skills/{s['id']}", expect=409)  # 管理员看得到全部
    assert mine["name"] in r["message"] and theirs["name"] in r["message"]


async def test_route_change_refusal_hides_teams_from_non_admin(plat, as_user):
    await plat.admin.post("/roles", {"code": "model_keeper", "name": "模型管理", "permissions": ["model:manage"]})
    keeper = await as_user("mk", "model_keeper", plat.team_a, admin=plat.admin)
    d2, _ = await new_model(plat, "only-a", scope="team", teams=[plat.team_a])
    await plat.agent(team_id=plat.team_b)
    route = f"/models/routes/{plat.routes['generic']}"
    r = await keeper.patch(route, {"deployment_id": d2["id"]}, expect=409)
    assert r["code"] == "ROUTE_TEAMS_NOT_GRANTED" and "乙队" not in str(r)
    assert not any(ch.isdigit() for ch in r["message"]), "不给数量"
    r = await plat.admin.patch(route, {"deployment_id": d2["id"]}, expect=409)
    assert "乙队" in r["message"]


async def test_check_details_hide_teams_the_developer_is_not_in(plat, as_user):
    """开发者管理的 Agent 被管理员共享给了丙队，丙队后来没了模型授权。
    开发者看检查结果、保存、发布时，都不会看到丙队的名字；管理员看得到。"""
    c = await plat.admin.post("/teams", {"name": "丙队", "code": "team-c"})
    d, r = await new_model(plat, "a-c", scope="team", teams=[plat.team_a, c["id"]])
    a = await plat.agent(model_route_id=r["id"], grant_team_ids=[c["id"]])
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_a]})
    dev = await as_user("da", "agent_developer", plat.team_a, admin=plat.admin)

    report = await dev.get(f"/agents/{a['id']}/check")
    assert "MODEL_NOT_GRANTED" in {e["code"] for e in report["draft"]["errors"]} and "丙队" not in str(report)
    r = await dev.put(f"/agents/{a['id']}", await config_of(plat, a["id"], name="改名"), expect=400)
    assert r["code"] == "MODEL_NOT_GRANTED" and "丙队" not in str(r)
    r = await publish(dev, a["id"], expect=400)
    assert r["code"] == "AGENT_CHECK_FAILED" and "丙队" not in str(r)
    assert "丙队" in str(await plat.admin.get(f"/agents/{a['id']}/check"))


# ---- P0-003：启用中的 Agent 发布新版本 ----


@pytest.mark.parametrize("problem", ["no_key", "model_disabled", "capability", "tool_unusable", "team_grant"])
async def test_enabled_agent_cannot_publish_a_version_it_could_not_enable(plat, as_user, worker, db, problem):
    """V1 已启用。草稿改坏了以后发布：要拒绝，V1 照常启用、照常能用，不多出新版本，也不改草稿。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    conv = await start(alice, a["id"], plat.team_a)
    assert (await ask(alice, conv, "你好"))["status"] == "COMPLETED"
    v1 = await current_version(db, a["id"])

    change, after = {}, None
    if problem == "no_key":
        _, r = await new_model(plat, "nokey", key=False)
        change = {"model_route_id": r["id"]}
    elif problem == "model_disabled":
        d, r = await new_model(plat, "off")
        change = {"model_route_id": r["id"]}
        after = ("PATCH", f"/models/deployments/{d['id']}", {"status": "disabled"})
    elif problem == "capability":
        _, r = await new_model(plat, "notools", caps=("streaming",))
        change = {"model_route_id": r["id"], "tool_ids": [plat.tools["add"]]}
    elif problem == "tool_unusable":
        change = {"tool_ids": [plat.tools["add"]]}
        after = ("PATCH", f"/tools/{plat.tools['add']}", {"enabled": False})
    else:
        d, r = await new_model(plat, "ab", scope="team", teams=[plat.team_a, plat.team_b])
        change = {"model_route_id": r["id"], "grant_team_ids": [plat.team_b]}
        after = ("PATCH", f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_a]})
    draft = await config_of(plat, a["id"], **change)
    await plat.admin.put(f"/agents/{a['id']}", draft)
    if after:
        await plat.admin.call(after[0], after[1], json=after[2])

    err = await publish(plat.admin, a["id"], expect=400)
    assert err["code"] == "AGENT_CHECK_FAILED"
    assert not (await plat.admin.get(f"/agents/{a['id']}/check"))["draft"]["ok"], "检查结果要和发布一致"
    assert await status_of(plat, a["id"]) == "enabled"
    assert await current_version(db, a["id"]) == v1
    assert await version_count(db, a["id"]) == 1
    now = await config_of(plat, a["id"])
    assert {k: v for k, v in now.items() if k != "expected_revision"} == {
        k: v for k, v in draft.items() if k != "expected_revision"
    }, "不能悄悄改草稿"
    assert (await ask(alice, conv, "还在吗"))["status"] == "COMPLETED"


async def test_disabled_agent_may_publish_without_key_and_stays_disabled(plat):
    a = await plat.published()
    await plat.admin.post(f"/agents/{a['id']}/disable")
    _, r = await new_model(plat, "nokey", key=False)
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], model_route_id=r["id"]))
    assert (await publish(plat.admin, a["id"]))["version_no"] == 2
    assert await status_of(plat, a["id"]) == "disabled"
    assert (await plat.admin.post(f"/agents/{a['id']}/enable", expect=400))["code"] == "AGENT_CHECK_FAILED"


async def pin_version(conn, version_id, route_id):
    """直接往数据库插版本时，同一个事务里也要插锁定记录，否则提交时被数据库拦下。指纹用真实算法算。"""
    from types import SimpleNamespace

    from app.modules.model import fingerprint as fp

    row = await conn.fetchrow(
        """select d.id, d.model_name, d.model_type, d.max_output_tokens, d.temperature, p.id as provider_id,
           p.provider_type, p.api_protocol, p.base_url from model_route r join model_deployment d on d.id = r.deployment_id
           join model_provider p on p.id = d.provider_id where r.id = $1""",
        route_id,
    )  # fmt: skip
    p = SimpleNamespace(id=row["provider_id"], provider_type=row["provider_type"], api_protocol=row["api_protocol"],
                        base_url=row["base_url"])  # fmt: skip
    await conn.execute(
        """insert into agent_version_model (version_id, deployment_id, route_id, source, state, fp_version,
           fingerprint, config) values ($1, $2, $3, 'publish', 'pinned', 1, $4, '{}')""",
        version_id, row["id"], route_id, fp.of(p, SimpleNamespace(**dict(row))),
    )  # fmt: skip


NEW_VERSION = """insert into agent_version (id, agent_id, kind, version_no, runtime_type, model_route_id,
    system_prompt, max_turns, permission_policy, tools, skills, release_note)
    values (gen_random_uuid(), $1, 'published', 2, 'generic', $2, '', 10, 'tool_default', '[]', '[]', '')
    returning id"""


async def test_enable_waits_for_publish_in_progress_and_checks_the_new_version(plat):
    """有人正在发布（锁住了 Agent，换成了没有密钥的新版本），这时启用要等它结束，再检查新的线上版本。"""
    _, r = await new_model(plat, "nokey", key=False)
    a = await plat.agent()
    await publish(plat.admin, a["id"])  # V1 有密钥，停用
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        aid = uuid.UUID(a["id"])
        await conn.execute("select id from agent_definition where id = $1 for update", aid)
        v2 = await conn.fetchval(NEW_VERSION, aid, uuid.UUID(r["id"]))
        await pin_version(conn, v2, uuid.UUID(r["id"]))
        await conn.execute("update agent_definition set current_version_id = $1 where id = $2", v2, aid)
        enable = asyncio.create_task(plat.admin.post(f"/agents/{a['id']}/enable", expect=400))
        await asyncio.sleep(0.5)
        assert not enable.done(), "启用要等发布结束"
        await tx.commit()
        assert (await enable)["code"] == "AGENT_CHECK_FAILED"
    finally:
        await conn.close()
    assert await status_of(plat, a["id"]) == "disabled"


async def test_publish_waits_for_enable_in_progress_and_then_needs_a_key(plat, db):
    """有人正在启用（锁住了 Agent），这时发布要等它结束；Agent 变成启用后，新版本也要能启用。"""
    _, r = await new_model(plat, "nokey", key=False)
    a = await plat.agent()
    await publish(plat.admin, a["id"])
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], model_route_id=r["id"]))
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        aid = uuid.UUID(a["id"])
        await conn.execute("select id from agent_definition where id = $1 for update", aid)
        await conn.execute("update agent_definition set status = 'enabled' where id = $1", aid)
        pub = asyncio.create_task(publish(plat.admin, a["id"], expect=400))
        await asyncio.sleep(0.5)
        assert not pub.done(), "发布要等启用结束"
        await tx.commit()
        assert (await pub)["code"] == "AGENT_CHECK_FAILED"
    finally:
        await conn.close()
    assert await version_count(db, a["id"]) == 1


async def test_delete_waits_for_first_publish_in_progress(plat):
    """有人正在第一次发布草稿，这时删除要等它结束，然后说明“已发布过”，而不是数据库报错。"""
    a = await plat.agent()
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        aid = uuid.UUID(a["id"])
        await conn.execute("select id from agent_definition where id = $1 for update", aid)
        v = await conn.fetchval(NEW_VERSION.replace(", 2,", ", 1,"), aid, uuid.UUID(plat.routes["generic"]))
        await pin_version(conn, v, uuid.UUID(plat.routes["generic"]))
        await conn.execute(
            "update agent_definition set current_version_id = $1, status = 'disabled' where id = $2", v, aid
        )
        delete = asyncio.create_task(plat.admin.delete(f"/agents/{a['id']}", expect=409))
        await asyncio.sleep(0.5)
        assert not delete.done(), "删除要等发布结束"
        await tx.commit()
        assert "已发布过" in (await delete)["message"]
    finally:
        await conn.close()


# ---- P0-004：排队任务开跑前再查一次 ----


async def stopped_before_runtime(plat, db, eid, code, started, version_id):
    """检查没通过：任务明确失败；Runtime 没启动（没有模型请求、没有工具调用）；
    不会被重试；版本绑定和审计记录都还在；错误里没有敏感信息。"""
    from app.modules.execution.executor import claim, reap

    e = await wait_done(plat.admin, eid)
    assert (e["status"], e["error_code"]) == ("FAILED", code)
    assert started == []
    assert await plat.admin.get(f"/executions/{eid}/model-calls") == []
    assert await plat.admin.get(f"/executions/{eid}/tool-calls") == []
    assert e["agent_version_id"] == version_id
    assert KEY not in str(e) and "http" not in (e["error_message"] or "")
    assert await claim("w2") is None
    await reap()
    assert (await plat.admin.get(f"/executions/{eid}"))["status"] == "FAILED"
    rows = await db.scalar(
        text("select count(*) from audit_log where action = 'execution.start' and detail->>'agent_version' = :v"),
        {"v": version_id},
    )
    assert rows >= 1


async def revoke_common(plat, user, change, team, *, debug):
    d = await deployment(plat, "generic")
    if change == "user_disabled":
        await plat.admin.patch(f"/users/{user.user_id}", {"status": "disabled"})
    elif change == "left_team":
        await plat.admin.delete(f"/teams/{team}/members/{user.user_id}")
    elif change == "role_revoked":
        # 普通任务：拿掉使用权限；调试：降成普通成员，拿掉调试（开发）权限
        await set_roles(plat, user, *(("member",) if debug else ()))
    elif change == "model_grant":
        other = plat.team_b if team == plat.team_a else plat.team_a
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [other]})
    elif change == "model_disabled":
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"status": "disabled"})
    elif change == "provider_disabled":
        await plat.admin.patch(f"/models/providers/{d['provider_id']}", {"status": "disabled"})
    else:
        return False
    return True


NORMAL = [("user_disabled", "FORBIDDEN"), ("left_team", "FORBIDDEN"), ("role_revoked", "FORBIDDEN"),
          ("agent_grant", "AGENT_NOT_GRANTED"), ("disabled", "AGENT_DISABLED"), ("archived", "AGENT_DISABLED"),
          ("model_grant", "MODEL_NOT_GRANTED"), ("model_disabled", "MODEL_DISABLED"),
          ("provider_disabled", "MODEL_DISABLED")]  # fmt: skip


@pytest.mark.parametrize(("change", "code"), NORMAL)
async def test_queued_normal_task_rechecks_before_runtime(plat, as_user, db, started, change, code):
    bob = await as_user("bob", "member", plat.team_b, admin=plat.admin)
    a = await plat.published(grant_team_ids=[plat.team_b])
    eid = await send(bob, await start(bob, a["id"], plat.team_b), "你好")
    version_id = (await plat.admin.get(f"/executions/{eid}"))["agent_version_id"]
    if not await revoke_common(plat, bob, change, plat.team_b, debug=False):
        if change == "agent_grant":
            await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], grant_team_ids=[]))
        else:
            await plat.admin.post(f"/agents/{a['id']}/{'disable' if change == 'disabled' else 'archive'}")
    await run_queued()
    await stopped_before_runtime(plat, db, eid, code, started, version_id)


DEBUG = [("user_disabled", "FORBIDDEN"), ("left_team", "FORBIDDEN"), ("role_revoked", "FORBIDDEN"),
         ("admin_revoked", "FORBIDDEN"), ("archived", "AGENT_DISABLED"), ("model_grant", "MODEL_NOT_GRANTED"),
         ("model_disabled", "MODEL_DISABLED"), ("provider_disabled", "MODEL_DISABLED")]  # fmt: skip


@pytest.mark.parametrize(("change", "code"), DEBUG)
async def test_queued_debug_task_rechecks_before_runtime(plat, as_user, db, started, change, code):
    if change == "admin_revoked":
        # 不在甲队的平台管理员调试甲队的 Agent，排队时被撤掉管理员身份
        user = await as_user("root2", "platform_admin")
    else:
        user = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    a = await plat.agent(tools=["add"])
    c = (await user.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    eid = await send(user, c, "你好")
    version_id = (await plat.admin.get(f"/executions/{eid}"))["agent_version_id"]
    if change == "admin_revoked":
        await set_roles(plat, user, "agent_developer")
    elif change == "archived":
        await publish(plat.admin, a["id"])
        await plat.admin.post(f"/agents/{a['id']}/archive")
    else:
        await revoke_common(plat, user, change, plat.team_a, debug=True)
    await run_queued()
    await stopped_before_runtime(plat, db, eid, code, started, version_id)


# ---- SC-001：归档后的历史会话只读 ----


async def test_archived_conversation_is_read_only(plat, as_user, worker):
    """归档后：本人还能看会话、消息、执行记录；不能发消息、重新执行、改标题、删除。
    管理员照样看不到别人的会话内容。取消归档后按启停规则处理。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    done = await ask(alice, c, "你好")
    assert done["status"] == "COMPLETED"
    await plat.admin.post(f"/agents/{a['id']}/archive")

    assert len(await alice.get(f"/conversations/{c}/messages")) == 2
    assert c in {x["id"] for x in (await alice.get("/conversations"))["items"]}
    assert (await alice.get(f"/executions/{done['id']}"))["status"] == "COMPLETED"
    for method, path, body in (
        ("PATCH", f"/conversations/{c}", {"title": "新标题"}),
        ("DELETE", f"/conversations/{c}", None),
        ("POST", f"/conversations/{c}/messages", {"content": "还在吗"}),
        ("POST", f"/conversations/{c}/rerun", {}),
    ):
        r = await alice.call(method, path, json=body, expect=409)
        assert r["code"] == "AGENT_ARCHIVED", path
    after = next(x for x in (await alice.get("/conversations"))["items"] if x["id"] == c)
    assert after["title"] != "新标题"
    await plat.admin.get(f"/conversations/{c}/messages", expect=404)

    # 取消归档后是停用的：标题能改、能删，但不能发消息；启用后才能发
    await plat.admin.post(f"/agents/{a['id']}/unarchive")
    await alice.patch(f"/conversations/{c}", {"title": "新标题"})
    await alice.post(f"/conversations/{c}/messages", {"content": "还在吗"}, expect=404)
    await plat.admin.post(f"/agents/{a['id']}/enable")
    assert (await ask(alice, c, "还在吗"))["status"] == "COMPLETED"


async def test_archived_debug_conversation_is_read_only(plat):
    a = await plat.agent()
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    await publish(plat.admin, a["id"])
    await plat.admin.post(f"/agents/{a['id']}/archive")
    for method, path, body in (
        ("PATCH", f"/conversations/{c}", {"title": "x"}),
        ("DELETE", f"/conversations/{c}", None),
    ):
        assert (await plat.admin.call(method, path, json=body, expect=409))["code"] == "AGENT_ARCHIVED"


async def test_archive_does_not_block_cancelling_a_task(plat, as_user):
    """归档前已经排队的任务，本人仍然可以取消。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    eid = await send(alice, await start(alice, a["id"], plat.team_a), "你好")
    await plat.admin.post(f"/agents/{a['id']}/archive")
    await alice.post(f"/executions/{eid}/cancel", {})
    assert (await alice.get(f"/executions/{eid}"))["status"] == "CANCELLED"


async def test_rename_waits_for_archive_in_progress(plat, as_user):
    """有人正在归档（锁住了 Agent），这时改标题要等它结束，然后按“已归档”拒绝。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        aid = uuid.UUID(a["id"])
        await conn.execute("select id from agent_definition where id = $1 for update", aid)
        await conn.execute("update agent_definition set status = 'archived', archived_at = now() where id = $1", aid)
        rename = asyncio.create_task(alice.patch(f"/conversations/{c}", {"title": "新标题"}, expect=409))
        await asyncio.sleep(0.5)
        assert not rename.done(), "改标题要等归档结束"
        await tx.commit()
        assert (await rename)["code"] == "AGENT_ARCHIVED"
    finally:
        await conn.close()


# ---- SC-002：调试快照和草稿修改、归档、删除、发布排队 ----


async def count_versions(db, agent_id, kind):
    return await db.scalar(
        text("select count(*) from agent_version where agent_id = :a and kind = :k"), {"a": agent_id, "k": kind}
    )


@pytest.mark.parametrize("change", ["draft", "archive", "delete", "publish"])
async def test_debug_snapshot_waits_for_agent_change_in_progress(plat, db, change):
    """调试时，检查草稿、生成调试版本、建执行记录，要和同一个 Agent 的其他改动排队。
    另一边先锁住 Agent 改了东西，调试要等它提交，再按改完的状态处理。"""
    _, nokey = await new_model(plat, "nokey", key=False)
    a = await plat.agent()
    if change == "archive":
        await publish(plat.admin, a["id"])
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    aid = uuid.UUID(a["id"])
    expect = {"draft": 400, "archive": 409, "delete": 404, "publish": 200}[change]
    body = await debug_body(c, "你好")  # 另一边用 SQL 直接改，不动 revision
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        await conn.execute("select id from agent_definition where id = $1 for update", aid)
        if change == "draft":  # 草稿改绑到没有 API Key 的模型
            await conn.execute("update agent_model_binding set model_route_id = $1 where agent_id = $2",
                               uuid.UUID(nokey["id"]), aid)  # fmt: skip
        elif change == "archive":
            await conn.execute(
                "update agent_definition set status = 'archived', archived_at = now() where id = $1", aid
            )
        elif change == "delete":
            await conn.execute("update agent_definition set status = 'deleted', code = 'del-race' where id = $1", aid)
        else:  # 第一次发布
            v = await conn.fetchval(NEW_VERSION.replace(", 2,", ", 1,"), aid, uuid.UUID(plat.routes["generic"]))
            await pin_version(conn, v, uuid.UUID(plat.routes["generic"]))
            await conn.execute(
                "update agent_definition set current_version_id = $1, status = 'disabled' where id = $2", v, aid
            )
        debug = asyncio.create_task(plat.admin.post(f"/conversations/{c}/messages", body, expect=expect))
        await asyncio.sleep(0.5)
        assert not debug.done(), "调试要等另一边结束"
        await tx.commit()
        r = await debug
    finally:
        await conn.close()
    if change == "draft":
        assert r["code"] == "AGENT_CHECK_FAILED"
    elif change == "archive":
        assert r["code"] == "AGENT_ARCHIVED"
    assert await count_versions(db, a["id"], "test") == (1 if change == "publish" else 0), "被拒绝时不留调试版本"


async def test_two_people_debugging_the_same_agent_do_not_block_each_other(plat, as_user):
    """两个开发者同时调试同一个 Agent：排队完成，不会互相等死。"""
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    a = await plat.agent()
    convs = [(u, (await u.post("/conversations/test", {"agent_id": a["id"]}))["id"]) for u in (plat.admin, dev)]
    sends = [u.post(f"/conversations/{c}/messages", await debug_body(c, "你好")) for u, c in convs]
    async with asyncio.timeout(20):
        done = await asyncio.gather(*sends)
    assert all(d["execution"]["status"] == "QUEUED" for d in done)
