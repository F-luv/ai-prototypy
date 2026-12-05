"""2.3.3 Agent 开发工作台：调试版本复用、Agent 级模型参数、输入变量、开场白、资源选择器、复制、收回授权提示、迁移 0009。
只用合成数据、假模型和假密钥。"""

import asyncio

import pytest
from model_kit import model, upstream
from platform_kit import ask, debug_body, revision, send, start
from sqlalchemy import text
from test_agent_lifecycle import config_of, deployment, new_model, publish
from test_agent_security_fixes import run_queued, set_roles, started  # noqa: F401
from test_model_pinning import change_model, requests_seen  # noqa: F401

# ---- 帮手 ----


async def test_versions(db, agent_id) -> list:
    rows = await db.execute(
        text("select id, source_revision from agent_version where agent_id = :a and kind = 'test' order by created_at"),
        {"a": agent_id},
    )
    return list(rows)


test_versions.__test__ = False  # 不是测试用例


async def save(plat, agent_id, expect=200, **change):
    return await plat.admin.put(f"/agents/{agent_id}", await config_of(plat, agent_id, **change), expect=expect)


async def debug(plat, a, text_="你好", user=None):
    user = user or plat.admin
    c = (await user.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    return c, (await user.post(f"/conversations/{c}/messages", await debug_body(c, text_)))["execution"]


# ---- 调试：revision 绑定、版本复用（AR-305） ----


async def test_debug_must_bind_the_saved_revision(plat, db):
    a = await plat.agent()
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    r = await plat.admin.post(f"/conversations/{c}/messages", {"content": "你好"}, expect=400)
    assert r["code"] == "AGENT_REVISION_REQUIRED"
    assert await test_versions(db, a["id"]) == [], "被拒绝时不生成调试版本"
    e = (await plat.admin.post(f"/conversations/{c}/messages", await debug_body(c, "你好")))["execution"]
    assert e["draft_revision"] == await revision(a["id"])
    await run_queued()
    stale = await revision(a["id"])
    await save(plat, a["id"], system_prompt="别人改了")
    r = await plat.admin.post(
        f"/conversations/{c}/messages", {"content": "再来", "expected_revision": stale}, expect=409
    )
    assert r["code"] == "AGENT_EDIT_CONFLICT", "调试的不是界面上那份草稿时拒绝"
    r = await plat.admin.post(f"/conversations/{c}/rerun", {"expected_revision": stale}, expect=409)
    assert r["code"] == "AGENT_EDIT_CONFLICT"
    r = await plat.admin.post(f"/conversations/{c}/rerun", {}, expect=400)
    assert r["code"] == "AGENT_REVISION_REQUIRED"
    assert len(await test_versions(db, a["id"])) == 1


async def test_debug_versions_grow_only_with_draft_changes(plat, db):
    """有效配置没变就复用；改了就新建；改回原样又复用原来那个。source_revision 只表示来源，
    实际用的草稿 revision 记在执行记录上。"""
    a = await plat.agent(system_prompt="第一版")
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    ids = []

    async def once():
        ids.append(await send(plat.admin, c, "你好"))
        await run_queued()

    for _ in range(3):
        await once()
    assert len(await test_versions(db, a["id"])) == 1
    await save(plat, a["id"], system_prompt="第二版")
    await once()
    await save(plat, a["id"], system_prompt="第一版")
    await once()
    rows = await test_versions(db, a["id"])
    assert len(rows) == 2, "改回原样复用原来的调试版本"
    runs = [await plat.admin.get(f"/executions/{i}") for i in ids]
    assert runs[4]["agent_version_id"] == runs[0]["agent_version_id"] == str(rows[0].id)
    assert rows[0].source_revision == runs[0]["draft_revision"] < runs[4]["draft_revision"], (
        "复用时版本的来源 revision 不冒充实际用的 revision"
    )


async def test_reused_debug_version_still_runs_live_checks(plat, db):
    a = await plat.agent()
    c, _ = await debug(plat, a)
    await run_queued()
    d = await deployment(plat, "generic")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_b]})
    r = await plat.admin.post(f"/conversations/{c}/messages", await debug_body(c, "再来"), expect=400)
    assert r["code"] == "AGENT_CHECK_FAILED" and "MODEL_NOT_GRANTED" in {e["code"] for e in r["details"]["errors"]}
    assert len(await test_versions(db, a["id"])) == 1


async def test_model_config_change_makes_a_new_debug_version(plat, db):
    a = await plat.agent()
    await debug(plat, a)
    await run_queued()
    d = await deployment(plat, "generic")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"temperature": 0.5})
    await debug(plat, a)
    assert len(await test_versions(db, a["id"])) == 2, "模型行为指纹在摘要里"


@pytest.mark.parametrize(
    "change",
    [{"model_params": {"max_output_tokens": 300}}, {"opening": "新开场白"},
     {"variables": [{"name": "city", "type": "text"}]}],
)  # fmt: skip
async def test_agent_settings_change_makes_a_new_debug_version(plat, db, change):
    """只改 Agent 参数、开场白或变量定义，也是新的有效配置：要新的调试版本，不能复用旧的。"""
    a = await plat.agent()
    await debug(plat, a)
    await run_queued()
    await save(plat, a["id"], **change)
    _, e = await debug(plat, a)
    rows = await test_versions(db, a["id"])
    assert len(rows) == 2 and e["agent_version_id"] == str(rows[1].id)


async def test_concurrent_debug_of_the_same_draft_creates_one_version(plat, as_user, db):
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    a = await plat.agent()
    convs = [(u, (await u.post("/conversations/test", {"agent_id": a["id"]}))["id"]) for u in (plat.admin, dev)]
    sends = [u.post(f"/conversations/{c}/messages", await debug_body(c, "你好")) for u, c in convs]
    async with asyncio.timeout(20):
        done = await asyncio.gather(*sends)
    assert done[0]["execution"]["agent_version_id"] == done[1]["execution"]["agent_version_id"]
    assert len(await test_versions(db, a["id"])) == 1


async def test_test_version_hash_is_unique_in_the_database(plat, db):
    """行锁之外，数据库部分唯一索引兜底：同一 Agent 同一摘要不能有两个调试版本。"""
    a = await plat.agent()
    await debug(plat, a)
    await run_queued()
    with pytest.raises(Exception, match="uq_agent_version_test_config"):
        await db.execute(text("""INSERT INTO agent_version (id, agent_id, kind, version_no, runtime_type, model_route_id,
            system_prompt, max_turns, permission_policy, tools, skills, release_note, config_hash, hash_version)
            SELECT gen_random_uuid(), agent_id, kind, 0, runtime_type, model_route_id, system_prompt, max_turns,
            permission_policy, tools, skills, '', config_hash, hash_version FROM agent_version
            WHERE agent_id = :a AND kind = 'test'"""), {"a": a["id"]})  # fmt: skip
    await db.rollback()


async def test_debug_session_never_crosses_conversations_or_users(plat, as_user, worker, requests_seen):  # noqa: F811
    """同一个调试版本，换一个会话（哪怕是同一个人）、换一个人，都不会接着别人的 SDK 会话。"""
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    a = await plat.agent("claude")
    c1 = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    await ask(plat.admin, c1, "一")
    await ask(plat.admin, c1, "二")
    assert requests_seen[-1]["resume"], "同一个会话、草稿没变：接着上一轮"
    c2 = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    await ask(plat.admin, c2, "新会话")
    assert requests_seen[-1]["resume"] is None and requests_seen[-1]["history"] == 0
    c3 = (await dev.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    await ask(dev, c3, "别人")
    assert requests_seen[-1]["resume"] is None and requests_seen[-1]["history"] == 0


async def test_latest_debug_conversation_is_only_your_own(plat, as_user):
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    a, b = await plat.agent(), await plat.agent()
    assert await plat.admin.get("/conversations/test/latest", params={"agent_id": a["id"]}) is None
    mine = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    await dev.post("/conversations/test", {"agent_id": a["id"]})
    assert (await plat.admin.get("/conversations/test/latest", params={"agent_id": a["id"]}))["id"] == mine
    assert await plat.admin.get("/conversations/test/latest", params={"agent_id": b["id"]}) is None, "换 Agent 不串"
    other = await as_user("bob", "agent_developer", plat.team_b, admin=plat.admin)
    await other.get("/conversations/test/latest", params={"agent_id": a["id"]}, expect=404)


# ---- Agent 级模型参数（AR-302） ----


async def test_params_rejected_when_the_model_cannot_take_them(plat):
    claude = await plat.agent("claude")
    r = await save(plat, claude["id"], expect=400, model_params={"temperature": 0.3})
    assert r["code"] == "AGENT_PARAM_UNSUPPORTED", "Claude Runtime 不能设 Temperature"
    d, route = await new_model(plat, "reason")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"model_type": "reasoning"})
    a = await plat.agent(model_route_id=route["id"])
    r = await save(plat, a["id"], expect=400, model_params={"temperature": 0.3})
    assert r["code"] == "AGENT_PARAM_UNSUPPORTED", "推理模型不能设 Temperature"
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"max_output_tokens": 1000})
    r = await save(plat, a["id"], expect=400, model_params={"max_output_tokens": 2000})
    assert r["code"] == "AGENT_PARAM_OVER_LIMIT", "不能超过模型配置的上限"
    await save(plat, a["id"], model_params={"max_output_tokens": 800})


async def test_unknown_support_is_reported_not_claimed(plat):
    """协议允许不等于这个模型一定接受：检查里明确说没验证。模型没配上限时不编造上限。"""
    a = await plat.agent()
    await save(plat, a["id"], model_params={"temperature": 0.2, "max_output_tokens": 300})
    report = (await plat.admin.get(f"/agents/{a['id']}/check"))["draft"]
    assert report["ok"]
    warned = [w["message"] for w in report["warnings"] if w["code"] == "AGENT_PARAM_UNVERIFIED"]
    assert any("没有验证" in m for m in warned) and any("真实上限" in m for m in warned)


async def test_params_reach_the_real_request_and_only_when_set(plat, as_user, worker):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    with upstream() as up:
        _, d = await model(plat.admin, up.url, max_output_tokens=4000, temperature=0.9)
        await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d["id"]})
        plain = await plat.published()
        tuned = await plat.published(model_params={"temperature": 0.3, "max_output_tokens": 500})
        for a in (plain, tuned):
            assert (await ask(alice, await start(alice, a["id"], plat.team_a), "你好"))["status"] == "COMPLETED"
        bodies = [r["body"] for r in up.seen if r["path"].endswith("/chat/completions")]
    assert (bodies[0]["temperature"], bodies[0]["max_tokens"]) == (0.9, 4000), "没设置：沿用模型的"
    assert (bodies[-1]["temperature"], bodies[-1]["max_tokens"]) == (0.3, 500), "设置了：用 Agent 的"


async def test_params_live_in_the_version_comparison_and_trace(plat, as_user, worker):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    await save(plat, a["id"], model_params={"max_output_tokens": 256})
    agent = await plat.admin.get(f"/agents/{a['id']}")
    assert agent["has_unpublished_changes"] and agent["model_params"] == {"max_output_tokens": 256}
    diff = await plat.admin.get(f"/agents/{a['id']}/diff")
    assert [c["field"] for c in diff["changes"]] == ["model_params"]
    v2 = await publish(plat.admin, a["id"])
    assert v2["model_params"] == {"max_output_tokens": 256}
    done = await ask(alice, await start(alice, a["id"], plat.team_a), "你好")
    trace = (await plat.admin.get(f"/executions/{done['id']}"))["model_trace"]
    assert trace["agent_params"] == {"max_output_tokens": 256}
    assert trace["effective_params"]["max_output_tokens"] == 256


async def test_old_clients_do_not_wipe_new_settings(plat):
    """老页面、老接口调用不传新字段：保持原样，不会被清空。"""
    a = await plat.agent()
    variables = [{"name": "city", "label": "城市", "type": "text"}]
    await save(plat, a["id"], model_params={"max_output_tokens": 300}, variables=variables, opening="欢迎",
               system_prompt="地区 {{city}}")  # fmt: skip
    await save(plat, a["id"], system_prompt="地区 {{city}}！")  # config_of 不带新字段，和老页面一样
    after = await plat.admin.get(f"/agents/{a['id']}")
    assert after["model_params"] == {"max_output_tokens": 300} and after["opening"] == "欢迎"
    assert [v["name"] for v in after["variables"]] == ["city"]


# ---- 输入变量和开场白（AR-303、AR-304） ----


VARS = [
    {"name": "city", "label": "城市", "type": "text", "required": True, "max_length": 20},
    {"name": "level", "label": "级别", "type": "enum", "options": ["普通", "重要"], "default": "普通"},
]


@pytest.mark.parametrize(
    "variables,prompt,code",
    [
        (VARS, "{{city}} {{unknown}}", "AGENT_VARIABLE_UNDEFINED"),
        (VARS + [VARS[0]], "{{city}}", "AGENT_VARIABLE_INVALID"),
        ([{"name": "x", "type": "enum", "options": []}], "", "AGENT_VARIABLE_INVALID"),
        ([{"name": "x", "type": "enum", "options": ["a"], "default": "b"}], "", "AGENT_VARIABLE_INVALID"),
        ([{"name": "x", "type": "text", "max_length": 3, "default": "toolong"}], "", "AGENT_VARIABLE_INVALID"),
    ],
)
async def test_variable_definitions_are_checked_on_save(plat, variables, prompt, code):
    a = await plat.agent()
    r = await save(plat, a["id"], expect=400, variables=variables, system_prompt=prompt)
    assert r["code"] == code


async def test_variable_name_and_count_limits(plat):
    a = await plat.agent()
    await save(plat, a["id"], expect=422, variables=[{"name": "Bad-Name", "type": "text"}])
    many = [{"name": f"v{i}", "type": "text"} for i in range(21)]
    await save(plat, a["id"], expect=422, variables=many)


async def test_values_are_checked_when_a_conversation_starts(plat, as_user):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published(variables=VARS, system_prompt="{{city}}/{{level}}")
    body = {"agent_id": a["id"], "team_id": plat.team_a}
    assert (await alice.post("/conversations", body, expect=400))["code"] == "AGENT_VARIABLE_REQUIRED"
    r = await alice.post("/conversations", body | {"variables": {"city": "上海", "level": "紧急"}}, expect=400)
    assert r["code"] == "AGENT_VARIABLE_INVALID", "不在选项里"
    r = await alice.post("/conversations", body | {"variables": {"city": "上" * 21}}, expect=400)
    assert r["code"] == "AGENT_VARIABLE_INVALID", "超长"
    r = await alice.post("/conversations", body | {"variables": {"city": "上海", "who": "x"}}, expect=400)
    assert r["code"] == "AGENT_VARIABLE_INVALID", "没有这个变量"
    c = await alice.post("/conversations", body | {"variables": {"city": "上海"}})
    assert c["variables"] == {"city": "上海", "level": "普通"}, "没填的用作者写的默认值"


async def test_values_are_substituted_literally_once(plat, as_user, worker, requests_seen):  # noqa: F811
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published(variables=VARS, system_prompt="城市={{city}}；级别={{level}}", opening="你好，我是助手")
    c = (await alice.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a,
                                             "variables": {"city": "{{level}}"}}))["id"]  # fmt: skip
    await ask(alice, c, "开始")
    assert requests_seen[-1]["prompt"] == "城市={{level}}；级别=普通", "替换进去的值不会再展开"
    assert "你好，我是助手" not in requests_seen[-1]["prompt"] and requests_seen[-1]["history"] == 0, "开场白不发给模型"
    msgs = await alice.get(f"/conversations/{c}/messages")
    assert [m["role"] for m in msgs] == ["user", "assistant"], "开场白不产生消息和执行"


async def test_variable_values_stay_with_the_owner(plat, as_user, worker):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published(variables=VARS, system_prompt="{{city}}")
    c = (await alice.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a,
                                             "variables": {"city": "保密城市甲"}}))["id"]  # fmt: skip
    done = await ask(alice, c, "你好")
    seen = str(await plat.admin.get(f"/executions/{done['id']}")) + str(await plat.admin.get("/executions"))
    assert "保密城市甲" not in seen, "管理者看执行记录看不到变量值"
    await plat.admin.get(f"/conversations/{c}/messages", expect=404)
    assert "保密城市甲" not in str(await plat.admin.get("/audit-logs", params={"size": 100}))


@pytest.mark.parametrize(
    "change,ok",
    [
        ({"variables": VARS + [{"name": "extra", "type": "text", "required": True}]}, False),  # 新增必填
        ({"variables": [VARS[0] | {"max_length": 1}, VARS[1]]}, False),  # 长度改小
        ({"variables": [VARS[0], VARS[1] | {"options": ["新选项"], "default": "新选项"}]}, False),  # 选项变了
        ({"variables": [VARS[0], VARS[1] | {"type": "text", "options": [], "default": None}]}, True),  # 改成文字仍符合
        ({"variables": [VARS[0]], "system_prompt": "{{city}}"}, True),  # 删掉变量：旧值不再使用
        ({"variables": VARS + [{"name": "note", "type": "text"}]}, True),  # 新增可选
    ],
)
async def test_history_conversations_are_checked_against_the_new_definition(plat, as_user, change, ok):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published(variables=VARS, system_prompt="{{city}}/{{level}}")
    c = (await alice.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a,
                                             "variables": {"city": "上海"}}))["id"]  # fmt: skip
    await save(plat, a["id"], **({"system_prompt": "{{city}}/{{level}}"} | change))
    await publish(plat.admin, a["id"])
    r = await alice.post(f"/conversations/{c}/messages", {"content": "你好"}, expect=200 if ok else 409)
    if not ok:
        assert r["code"] == "AGENT_VARIABLES_CHANGED" and "新建会话" in r["message"]
        assert (await alice.get(f"/conversations/{c}/messages")) == [], "被拒绝时不留消息"


async def test_worker_rechecks_variables_before_running(plat, as_user, db, started):  # noqa: F811
    """排队期间 Agent 重新发布、加了必填变量：开跑前再查，不调用模型。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published(variables=VARS, system_prompt="{{city}}")
    c = (await alice.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a,
                                             "variables": {"city": "上海"}}))["id"]  # fmt: skip
    eid = await send(alice, c, "你好")
    v = (await plat.admin.get(f"/executions/{eid}"))["agent_version_id"]
    await db.execute(text("""UPDATE conversation SET variables = '{}'::jsonb WHERE id = :c"""), {"c": c})
    await db.commit()
    await run_queued()
    done = await alice.get(f"/executions/{eid}")
    assert done["status"] == "FAILED" and done["error_code"] == "AGENT_VARIABLES_CHANGED"
    assert done["agent_version_id"] == v
    assert await plat.admin.get(f"/executions/{eid}/model-calls") == [] and started == [], "没启动 Runtime"


async def test_rendered_prompt_length_is_limited(plat, as_user):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    defs = [{"name": f"v{i}", "type": "text", "max_length": 2000} for i in range(6)]
    prompt = "x" * 49_900 + "".join("{{" + f"v{i}" + "}}" for i in range(6))
    a = await plat.published(variables=defs, system_prompt=prompt)
    c = (await alice.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a,
                                             "variables": {f"v{i}": "y" * 2000 for i in range(6)}}))["id"]  # fmt: skip
    r = await alice.post(f"/conversations/{c}/messages", {"content": "你好"}, expect=409)
    assert r["code"] == "AGENT_VARIABLES_CHANGED" and "60000" in r["message"]


async def test_variables_and_opening_are_in_versions_and_restore(plat, as_user):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published(variables=VARS, system_prompt="{{city}}", opening="开场一")
    v1 = (await plat.admin.get(f"/agents/{a['id']}/versions"))[0]
    await save(plat, a["id"], opening="开场二", variables=[], system_prompt="无变量")
    await publish(plat.admin, a["id"])
    assert (await plat.admin.get(f"/agents/{a['id']}/versions/{v1['id']}"))["opening"] == "开场一", "版本不可变"
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1['id']}/restore-preview")
    await plat.admin.post(f"/agents/{a['id']}/versions/{v1['id']}/restore",
                          {"expected_revision": plan["revision"], "digest": plan["digest"]})  # fmt: skip
    draft = await plat.admin.get(f"/agents/{a['id']}")
    assert draft["opening"] == "开场一" and [v["name"] for v in draft["variables"]] == ["city", "level"]
    usable = next(x for x in await alice.get("/agents/usable") if x["id"] == a["id"])
    assert usable["opening"] == "开场二", "用户看到的是线上版本的开场白"


# ---- 资源选择器（AR-301、D-02） ----


async def test_resource_options_use_the_real_owning_team(plat, as_user):
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    a = await plat.agent()
    r = await dev.get("/agents/resource-options", params={"agent_id": a["id"], "team_id": plat.team_b})
    assert r["team"]["id"] == plat.team_a, "不信任传进来的 team_id"
    outsider = await as_user("bob", "agent_developer", plat.team_b, admin=plat.admin)
    await outsider.get("/agents/resource-options", params={"agent_id": a["id"]}, expect=404)
    await dev.get("/agents/resource-options", params={"team_id": plat.team_b}, expect=404)
    r = await dev.get("/agents/resource-options",
                      params={"agent_id": a["id"], "share_team_ids": [plat.team_b]})  # fmt: skip
    assert r["share_team_ids"] == [], "开发者不能共享给自己不在的团队，这里也不算"


async def test_resource_options_never_leak_invisible_resources(plat, as_user):
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    hidden, _ = await new_model(plat, "secret-model", scope="team", teams=[plat.team_b])
    await plat.admin.patch(f"/tools/{plat.tools['add']}", {"team_ids": [plat.team_b]})
    a = await plat.agent()
    mine = await dev.get("/agents/resource-options", params={"agent_id": a["id"]})
    blob = str(mine)
    assert "secret-model" not in blob and "乙队" not in blob and "base_url" not in blob and "sk-" not in blob
    assert all(t["tool_name"] != "add" for t in mine["tools"]), "只授权给别的团队的工具，开发者看不到"
    full = await plat.admin.get("/agents/resource-options", params={"agent_id": a["id"]})
    secret = next(x for x in full["routes"] if x["deployment_name"] == "secret-model")
    assert not secret["usable"] and secret["errors"][0]["code"] == "MODEL_NOT_GRANTED" and "base_url" in secret
    assert full["can_create_route"] and not mine["can_create_route"]
    assert any(t["tool_name"] == "add" and not t["usable"] for t in full["tools"])
    assert hidden["id"] in {x["deployment_id"] for x in full["routes"]}


async def test_bound_resources_explain_why_they_stopped_working(plat, as_user):
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    a = await plat.agent(tools=["add"])
    d = await deployment(plat, "generic")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_b]})
    await plat.admin.patch(f"/tools/{plat.tools['add']}", {"enabled": False})
    r = await dev.get("/agents/resource-options", params={"agent_id": a["id"]})
    bound = next(x for x in r["routes"] if x["bound"])
    assert not bound["usable"] and bound["errors"][0]["code"] == "MODEL_NOT_GRANTED" and bound["errors"][0]["hint"]
    tool = next(t for t in r["tools"] if t["bound"])
    assert not tool["usable"] and tool["reason"] == "工具没启用"


async def test_resource_options_report_capability_and_params(plat):
    a = await plat.agent("claude")
    r = await plat.admin.get("/agents/resource-options", params={"agent_id": a["id"]})
    claude = next(x for x in r["routes"] if x["bound"])
    assert claude["params"]["temperature"]["status"] == "unsupported"
    generic = next(x for x in r["routes"] if x["runtime_type"] == "generic")
    assert not generic["usable"] and "RUNTIME_MISMATCH" in {e["code"] for e in generic["errors"]}
    assert generic["params"]["temperature"]["status"] == "unverified"
    assert claude["tool_calls"] in ("verified", "declared")


# ---- 复制（AR-306、D-03） ----


async def test_copy_makes_a_fresh_draft_without_shares_history_or_state(plat, db):
    a = await plat.published(tools=["add"], grant_team_ids=[plat.team_b], variables=VARS[:1],
                             system_prompt="{{city}}", opening="开场", model_params={"max_output_tokens": 300})  # fmt: skip
    r = await plat.admin.post(f"/agents/{a['id']}/copy", {"code": "copy-1", "name": "副本", "team_id": plat.team_a})
    b = r["agent"]
    assert (b["status"], b["revision"], b["current_version_id"], b["grant_team_ids"]) == ("draft", 0, None, [])
    assert b["tool_ids"] == [plat.tools["add"]] and b["opening"] == "开场"
    assert b["model_params"] == {"max_output_tokens": 300} and [v["name"] for v in b["variables"]] == ["city"]
    n = await db.scalar(text("select count(*) from agent_version where agent_id = :a"), {"a": b["id"]})
    m = await db.scalar(text("select count(*) from conversation where agent_id = :a"), {"a": b["id"]})
    assert (n, m) == (0, 0)


async def test_copy_needs_manage_rights_on_both_sides(plat, as_user):
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    other = await as_user("bob", "agent_developer", plat.team_b, admin=plat.admin)
    a = await plat.agent()
    await dev.post(f"/agents/{a['id']}/copy", {"code": "c1", "name": "x", "team_id": plat.team_b}, expect=404)
    await other.post(f"/agents/{a['id']}/copy", {"code": "c2", "name": "x", "team_id": plat.team_b}, expect=404)
    await dev.post(f"/agents/{a['id']}/copy", {"code": "c3", "name": "x", "team_id": plat.team_a})


async def test_copy_never_swaps_the_model_silently(plat):
    _, only_a = await new_model(plat, "only-a", scope="team", teams=[plat.team_a])
    a = await plat.agent(model_route_id=only_a["id"])
    body = {"code": "to-b", "name": "x", "team_id": plat.team_b}
    plan = await plat.admin.post(f"/agents/{a['id']}/copy", body | {"dry_run": True})
    assert "没有模型 only-a 的授权" in plan["route_problem"]
    r = await plat.admin.post(f"/agents/{a['id']}/copy", body, expect=409)
    assert r["code"] == "COPY_ROUTE_UNUSABLE"
    b = (await plat.admin.post(f"/agents/{a['id']}/copy", body | {"model_route_id": plat.routes["generic"]}))["agent"]
    assert b["model_route_id"] == plat.routes["generic"], "用户明确选了别的模型才换"


async def test_copy_drops_unusable_tools_only_after_confirmation(plat):
    await plat.admin.patch(f"/tools/{plat.tools['add']}", {"team_ids": [plat.team_a]})
    a = await plat.agent(tools=["add"])
    body = {"code": "to-b", "name": "x", "team_id": plat.team_b}
    r = await plat.admin.post(f"/agents/{a['id']}/copy", body, expect=409)
    assert r["code"] == "COPY_RESOURCES_UNUSABLE" and r["details"]["unusable"]["tools"] == ["add"]
    b = (await plat.admin.post(f"/agents/{a['id']}/copy", body | {"drop_unusable": True}))["agent"]
    assert b["tool_ids"] == []
    logs = [x for x in (await plat.admin.get("/audit-logs", params={"size": 100}))["items"]
            if x["action"] == "agent.copy"]  # fmt: skip
    assert "add" in str(logs[0])


async def test_copy_from_an_old_version_lists_what_changed(plat):
    a = await plat.published()
    v1 = (await plat.admin.get(f"/agents/{a['id']}/versions"))[0]
    d2, _ = await new_model(plat, "newer")
    await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d2["id"]})
    plan = await plat.admin.post(f"/agents/{a['id']}/copy", {"code": "old", "name": "x", "team_id": plat.team_a,
                                                             "source": v1["id"], "dry_run": True})  # fmt: skip
    assert plan["source"] == "v1" and any("现在指向 newer" in n for n in plan["notes"])


async def test_copy_code_conflict_suggests_a_free_code(plat):
    a = await plat.agent()
    r = await plat.admin.post(f"/agents/{a['id']}/copy", {"code": a["code"], "name": "x", "team_id": plat.team_a},
                              expect=409)  # fmt: skip
    assert r["code"] == "AGENT_CODE_EXISTS" and r["details"]["suggested_code"] == f"{a['code']}-copy"


# ---- 收回模型授权前的提示 ----


async def test_revoking_a_grant_lists_affected_agents_without_blocking(plat, as_user):
    a = await plat.published()
    d = await deployment(plat, "generic")
    r = await plat.admin.get(f"/models/deployments/{d['id']}/users", params={"keep_team_ids": [plat.team_b]})
    assert [x["id"] for x in r["agents"]] == [a["id"]]
    r = await plat.admin.get(f"/models/deployments/{d['id']}/users", params={"keep_team_ids": [plat.team_a]})
    assert r["agents"] == []
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    await dev.get(f"/models/deployments/{d['id']}/users", expect=403)
    # 只是提示：收回授权本身不需要确认，紧急撤权不受影响
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_b]})


async def test_revoke_hint_hides_agents_the_viewer_cannot_manage(plat, as_user):
    viewer = await as_user("mm", "agent_developer", plat.team_b, admin=plat.admin)
    await plat.admin.post("/roles", {"code": "model_admin", "name": "模型管理", "permissions": ["model:manage"]})
    await set_roles(plat, viewer, "agent_developer", "model_admin")
    await plat.published()
    d = await deployment(plat, "generic")
    r = await viewer.get(f"/models/deployments/{d['id']}/users")
    assert r == {"agents": [], "others": True}


# ---- 迁移 0009（AR-308） ----


async def test_migration_0009():
    """只加列和索引；旧版本不会凭空出现未发布的修改；用过任何新功能就拒绝回退。只用合成数据。"""
    import os
    import subprocess
    import sys

    import asyncpg
    from conftest import BACKEND, BASE
    from test_agent_lifecycle import OLD_DATA

    root, name = BASE.replace("+asyncpg", ""), "aap_test_mig9"
    admin = await asyncpg.connect(root + "/postgres")
    await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    await admin.execute(f"CREATE DATABASE {name}")

    def alembic(*args):
        env = os.environ | {"AAP_DATABASE_URL": f"{BASE}/{name}"}
        return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True,
                              text=True)  # fmt: skip

    try:
        # 0007 上准备旧数据（一个启用的 Agent 和它的版本），升级到 0008（补记锁定），再测 0009
        assert alembic("upgrade", "0007").returncode == 0
        m = await asyncpg.connect(f"{root}/{name}")
        await m.execute(OLD_DATA)
        agent = await m.fetchval("""INSERT INTO agent_definition (id, team_id, code, name, description, runtime_type,
            system_prompt, max_turns, permission_policy, status) VALUES (gen_random_uuid(),
            '00000000-0000-0000-0000-000000000002', 'old', 'old', '', 'generic', '', 10, 'tool_default', 'draft')
            RETURNING id""")  # fmt: skip
        v = await m.fetchval("""INSERT INTO agent_version (id, agent_id, kind, version_no, runtime_type, model_route_id,
            system_prompt, max_turns, permission_policy, tools, skills, release_note) VALUES (gen_random_uuid(), $1,
            'published', 1, 'generic', '00000000-0000-0000-0000-000000000005', '提示词', 10, 'tool_default', '[]',
            '[]', '') RETURNING id""", agent)  # fmt: skip
        await m.execute(
            "UPDATE agent_definition SET current_version_id = $1, status = 'enabled' WHERE id = $2", v, agent
        )
        assert alembic("upgrade", "0008").returncode == 0
        old_columns = "id, agent_id, kind, version_no, runtime_type, model_route_id, system_prompt, max_turns, " \
                      "permission_policy, tools, skills, release_note, created_at, created_by"  # fmt: skip
        snapshot = (f"SELECT md5(string_agg(t::text, ',' ORDER BY id)) FROM (SELECT {old_columns} "  # noqa: S608
                    "FROM agent_version) t")  # fmt: skip
        before = await m.fetchval(snapshot)
        # 还有没结束的任务：拒绝升级
        uid = await m.fetchval("""INSERT INTO sys_user (id, username, display_name, password_hash, status,
            must_change_password) VALUES (gen_random_uuid(), 'u', 'u', 'x', 'active', false) RETURNING id""")
        conv = await m.fetchval("""INSERT INTO conversation (id, title, agent_id, user_id, team_id, is_test, status)
            VALUES (gen_random_uuid(), 't', $1, $2, '00000000-0000-0000-0000-000000000002', false, 'active')
            RETURNING id""", agent, uid)  # fmt: skip
        msg = await m.fetchval("""INSERT INTO message (id, conversation_id, seq, role, content, superseded)
            VALUES (gen_random_uuid(), $1, 1, 'user', 'x', false) RETURNING id""", conv)  # fmt: skip
        await m.execute("""INSERT INTO execution (id, conversation_id, user_message_id, agent_id, agent_version_id,
            runtime_type, model_id, user_id, team_id, status, input_tokens, output_tokens) VALUES
            (gen_random_uuid(), $1, $2, $3, $4, 'generic', '00000000-0000-0000-0000-000000000004', $5,
            '00000000-0000-0000-0000-000000000002', 'QUEUED', 0, 0)""", conv, msg, agent, v, uid)  # fmt: skip
        r = alembic("upgrade", "0009")
        assert r.returncode != 0 and "没结束的任务" in r.stderr
        await m.execute("UPDATE execution SET status = 'COMPLETED'")
        assert alembic("upgrade", "0009").returncode == 0
        after = await m.fetchval(snapshot)
        assert after == before, "旧版本的内容一点没变"
        defaults = await m.fetchrow("""SELECT count(*) FILTER (WHERE model_params = '{}' AND variables = '[]'
            AND opening = '' AND config_hash IS NULL AND source_revision IS NULL) AS fresh, count(*) AS total
            FROM agent_version""")  # fmt: skip
        assert defaults["fresh"] == defaults["total"]
        # 没用过新功能：可以回退，再升级回来
        assert alembic("downgrade", "0008").returncode == 0
        assert alembic("upgrade", "0009").returncode == 0
        # 用过任何一项新功能：拒绝回退，什么都不删
        for change, undo, why in (
            ("UPDATE agent_definition SET opening = 'x'", "UPDATE agent_definition SET opening = ''", "开场白"),
            ("UPDATE agent_definition SET model_params = '{\"temperature\": 0.1}'",
             "UPDATE agent_definition SET model_params = '{}'", "模型参数"),
            ("UPDATE conversation SET variables = '{\"a\": \"b\"}'", "UPDATE conversation SET variables = '{}'",
             "会话填过输入变量"),
            ("UPDATE execution SET draft_revision = 1", "UPDATE execution SET draft_revision = NULL", "草稿 revision"),
        ):  # fmt: skip
            await m.execute(change)
            r = alembic("downgrade", "0008")
            assert r.returncode != 0 and why in r.stderr, r.stderr[-400:]
            assert await m.fetchval("SELECT version_num FROM alembic_version") == "0009"
            await m.execute(undo)
        # 升级后生成的版本（带来源 revision）：拒绝回退。版本不能改，所以单独建一个
        await m.execute("""DROP TRIGGER IF EXISTS trg_agent_version_has_model ON agent_version""")
        await m.execute("""INSERT INTO agent_version (id, agent_id, kind, version_no, runtime_type, model_route_id,
            system_prompt, max_turns, permission_policy, tools, skills, release_note, source_revision)
            SELECT gen_random_uuid(), agent_id, 'test', 0, runtime_type, model_route_id, '', 10, 'tool_default',
            '[]', '[]', '', 3 FROM agent_version LIMIT 1""")  # fmt: skip
        r = alembic("downgrade", "0008")
        assert r.returncode != 0 and "升级后生成的版本" in r.stderr
        await m.close()
    finally:
        await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await admin.close()
