"""2.3.2 版本与配置治理：模型锁定、行为指纹、影响确认、revision、版本比较和恢复、执行追溯、迁移 0008。

都用假模型和假密钥，不会连到真实模型服务。
"""

import asyncio
import uuid

import pytest
from platform_kit import KEY, ask, debug_body, revision, send, start, wait_done
from sqlalchemy import text
from test_agent_lifecycle import config_of, deployment, mark_verified, new_model, publish, raw, status_of
from test_agent_security_fixes import pin_version, run_queued, set_roles, started  # noqa: F401

# ---- 帮手 ----


async def model_name_used(plat, eid):
    """这次执行实际请求的模型名，来自模型调用记录。"""
    calls = await plat.admin.get(f"/executions/{eid}/model-calls")
    return calls[0]["model_name"]


async def pin_row(db, version_id):
    return (
        (await db.execute(text("select * from agent_version_model where version_id = :v"), {"v": version_id}))
        .mappings()
        .first()
    )


async def change_model(plat, path, change, expect=200):
    """改会影响已发布版本的配置：先拿到确认凭证，再带上它提交。"""
    r = await plat.admin.patch(path, change, expect=409)
    assert r["code"] == "MODEL_CHANGE_NEEDS_CONFIRM"
    return await plat.admin.patch(path, change | {"confirm_token": r["details"]["token"]}, expect=expect)


# ---- 行为指纹 ----


def test_fingerprint_covers_behavior_fields_only():
    """进指纹的字段改了，指纹就变；不进的（超时、显示名、能力、启停）改了不变。"""
    from types import SimpleNamespace

    from app.modules.model import fingerprint as fp

    p = SimpleNamespace(id=uuid.uuid4(), provider_type="deepseek", api_protocol="openai_chat",
                        base_url="https://a.example/v1", name="p", status="enabled")  # fmt: skip
    d = SimpleNamespace(id=uuid.uuid4(), model_name="m", model_type="chat", max_output_tokens=None,
                        temperature=0.5, timeout_seconds=30, name="d", capabilities=["tools"], status="enabled")  # fmt: skip
    base = fp.of(p, d)
    assert base == fp.of(p, d), "同一份配置，指纹固定"
    for obj, field, value in ((p, "base_url", "https://b.example/v1"), (p, "provider_type", "openai"),
                              (p, "api_protocol", "x"), (d, "model_name", "m2"), (d, "model_type", "reasoning"),
                              (d, "max_output_tokens", 100), (d, "temperature", 0.6)):  # fmt: skip
        old = getattr(obj, field)
        setattr(obj, field, value)
        assert fp.of(p, d) != base, field
        setattr(obj, field, old)
    for obj, field, value in ((d, "timeout_seconds", 99), (d, "name", "改名"), (p, "name", "改名"),
                              (d, "capabilities", []), (d, "status", "disabled"), (p, "status", "disabled")):  # fmt: skip
        setattr(obj, field, value)
        assert fp.of(p, d) == base, field


def test_migration_uses_the_same_fingerprint_algorithm():
    """迁移里的副本和业务代码的算法，同一份配置算出同一个指纹。"""
    import importlib.util
    from types import SimpleNamespace

    from conftest import BACKEND

    from app.modules.model import fingerprint as fp

    spec = importlib.util.spec_from_file_location("m0008", BACKEND / "migrations/versions/0008_model_pinning.py")
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    row = SimpleNamespace(deployment_id=uuid.uuid4(), provider_id=uuid.uuid4(), provider_type="anthropic",
                          api_protocol="anthropic_messages", base_url="https://x/", model_name="中文名",
                          model_type="chat", max_output_tokens=10, temperature=None)  # fmt: skip
    p = SimpleNamespace(id=row.provider_id, provider_type=row.provider_type, api_protocol=row.api_protocol,
                        base_url=row.base_url)  # fmt: skip
    d = SimpleNamespace(id=row.deployment_id, model_name=row.model_name, model_type=row.model_type,
                        max_output_tokens=row.max_output_tokens, temperature=row.temperature)  # fmt: skip
    assert mig._fingerprint_v1(row) == fp.of(p, d)


# ---- 锁定：换路由、停用路由 ----


async def test_route_change_keeps_old_version_on_old_model(plat, as_user, worker, db):
    """换路由后：已发布版本继续用原来的模型；重新发布后用新模型。草稿文字没改，也能重新发布。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    assert await model_name_used(plat, (await ask(alice, c, "一"))["id"]) == "deepseek-chat"
    d2, _ = await new_model(plat, "m2")
    await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d2["id"]})
    assert await model_name_used(plat, (await ask(alice, c, "二"))["id"]) == "deepseek-chat", "旧版本不跟着路由走"
    agent = await plat.admin.get(f"/agents/{a['id']}")
    assert agent["has_unpublished_changes"], "路由换了模型，草稿文字没变，也算有未发布的修改"
    await publish(plat.admin, a["id"])
    assert await model_name_used(plat, (await ask(alice, c, "三"))["id"]) == "m-m2"
    v2 = (await plat.admin.get(f"/agents/{a['id']}/versions"))[0]
    assert (v2["version_no"], v2["model"]["deployment_id"], v2["model"]["source"]) == (2, d2["id"], "publish")


async def test_disabled_route_does_not_stop_pinned_version(plat, as_user, worker):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"status": "disabled"})
    assert (await ask(alice, c, "你好"))["status"] == "COMPLETED"
    assert (await plat.admin.get(f"/agents/{a['id']}/check"))["current"]["ok"], "启用检查也不看路由"
    # 草稿和新发布仍然看路由
    report = (await plat.admin.get(f"/agents/{a['id']}/check"))["draft"]
    assert "MODEL_DISABLED" in {e["code"] for e in report["errors"]}


@pytest.mark.parametrize("change", ["deployment", "provider", "grant"])
async def test_model_provider_grant_still_block(plat, as_user, db, started, change):  # noqa: F811
    """停用模型、停用供应商、收回授权，发消息和 Worker 开跑前都会挡住。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, "排队中")
    d = await deployment(plat, "generic")
    if change == "deployment":
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"status": "disabled"})
    elif change == "provider":
        await plat.admin.patch(f"/models/providers/{d['provider_id']}", {"status": "disabled"})
    else:
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_b]})
    want = "MODEL_NOT_GRANTED" if change == "grant" else "MODEL_DISABLED"
    await run_queued()
    e = await wait_done(plat.admin, eid)
    assert (e["status"], e["error_code"]) == ("FAILED", want) and started == []
    r = await alice.post(f"/conversations/{c}/messages", {"content": "再来"}, expect=400)
    assert r["code"] == want


@pytest.mark.parametrize("how", ["not_declared", "verified_false"])
async def test_worker_rechecks_required_capability(plat, as_user, db, started, how):  # noqa: F811
    """排队期间模型能力变了：Worker 不启动 Runtime。测试说不支持时，只有声明也不行。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published(tools=["add"])
    eid = await send(alice, await start(alice, a["id"], plat.team_a), "算一下")
    d = await deployment(plat, "generic")
    if how == "not_declared":
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"capabilities": ["streaming"]})
    else:
        await mark_verified(db, d["id"], {"tools": False})
    await run_queued()
    e = await wait_done(plat.admin, eid)
    want = "CAPABILITY_MISSING" if how == "not_declared" else "CAPABILITY_FAILED"
    assert (e["status"], e["error_code"]) == ("FAILED", want) and started == []


async def test_worker_rejects_task_whose_model_differs_from_pin(plat, as_user, db, started):  # noqa: F811
    """最后一道防线：任务记下的模型和版本锁定的不一样（正常不会发生），Worker 拒绝运行，不调用模型。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    eid = await send(alice, await start(alice, a["id"], plat.team_a), "你好")
    other, _ = await new_model(plat, "other")
    await db.execute(text("update execution set model_id = :m where id = :e"), {"m": other["id"], "e": eid})
    await db.commit()
    await run_queued()
    e = await wait_done(plat.admin, eid)
    assert (e["status"], e["error_code"]) == ("FAILED", "MODEL_CHANGED") and started == []


async def test_key_rotation_and_timeout_do_not_change_fingerprint(plat, as_user, worker, db):
    """换密钥、改超时不影响已发布版本，也不需要确认。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    d = await deployment(plat, "generic")
    await plat.admin.patch(f"/models/providers/{d['provider_id']}", {"api_key": KEY + "-new"})
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"timeout_seconds": 77, "name": "改个显示名"})
    done = await ask(alice, c, "你好")
    assert done["status"] == "COMPLETED"
    assert (await plat.admin.get(f"/executions/{done['id']}"))["model_trace"]["timeout_seconds"] == 77
    assert not (await plat.admin.get(f"/agents/{a['id']}"))["model_changed"]


async def test_behavior_change_never_silently_used(plat, as_user, db, started):  # noqa: F811
    """确认改了行为配置以后：旧版本发消息被拒绝，已经排队的任务 Worker 也拒绝，不会悄悄用新配置。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, "排队中")
    d = await deployment(plat, "generic")
    await change_model(plat, f"/models/deployments/{d['id']}", {"temperature": 0.3})
    await run_queued()
    e = await wait_done(plat.admin, eid)
    assert (e["status"], e["error_code"]) == ("FAILED", "MODEL_CHANGED") and started == []
    assert e["model_trace"] is None, "开跑前就被拦下，没调用模型，不记实际配置"
    r = await alice.post(f"/conversations/{c}/messages", {"content": "再来"}, expect=400)
    assert r["code"] == "MODEL_CHANGED"
    agent = await plat.admin.get(f"/agents/{a['id']}")
    assert agent["model_changed"] and agent["status"] == "enabled", "不自动停用，界面上提示要重新发布"
    err = await plat.admin.post(f"/agents/{a['id']}/enable", expect=400)
    assert "MODEL_CHANGED" in {x["code"] for x in err["details"]["errors"]}


# ---- 影响确认 ----


async def test_impact_covers_every_executable_version(plat, as_user, db):
    """影响范围：启用 Agent 的线上版本、排队任务的版本（含调试版本）算马上受影响；停用、归档的算以后受影响。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    on = await plat.published(name="启用的", code="imp-on")
    off = await plat.published(name="停用的", code="imp-off")
    await plat.admin.post(f"/agents/{off['id']}/disable")
    gone = await plat.published(name="归档的", code="imp-gone")
    await plat.admin.post(f"/agents/{gone['id']}/archive")
    draft = await plat.agent(name="调试中", code="imp-draft")
    tc = (await plat.admin.post("/conversations/test", {"agent_id": draft["id"]}))["id"]
    await send(plat.admin, tc, "排队的调试")
    await send(alice, await start(alice, on["id"], plat.team_a), "排队的普通任务")
    d = await deployment(plat, "generic")
    impact = await plat.admin.get(f"/models/deployments/{d['id']}/impact")
    assert {x["name"] for x in impact["immediate"]} == {"启用的", "调试中"}
    assert {x["name"] for x in impact["potential"]} == {"停用的", "归档的"}
    assert {x["kind"] for x in impact["immediate"]} == {"published", "test"}


@pytest.mark.parametrize("how", ["expired", "tampered", "other_admin", "other_change", "impact_changed", "lost_team"])
async def test_confirm_token_is_rejected_when_anything_differs(plat, as_user, monkeypatch, how):
    from app.modules.model import confirm

    perms = ["model:manage", "agent:manage", "agent:use"]
    await plat.admin.post("/roles", {"code": "model_dev", "name": "模型和开发", "permissions": perms})
    keeper = await as_user("keeper", "model_dev", plat.team_a, admin=plat.admin)
    await plat.published()
    d = await deployment(plat, "generic")
    path = f"/models/deployments/{d['id']}"
    if how == "expired":
        monkeypatch.setattr(confirm, "TTL_SECONDS", -1)
    r = await keeper.patch(path, {"temperature": 0.3}, expect=409)
    token = r["details"]["token"]
    body = {"temperature": 0.3, "confirm_token": token}
    who = keeper
    if how == "tampered":
        # 内容原样解出来，只把过期时间往后延，再配上原来的签名：只有签名检查能发现
        import base64
        import json

        payload, sig = token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        claims["exp"] += 3600
        forged = base64.urlsafe_b64encode(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode())
        body["confirm_token"] = forged.decode().rstrip("=") + "." + sig
    elif how == "other_admin":
        who = await as_user("root2", "platform_admin")
    elif how == "other_change":
        body["temperature"] = 0.4
    elif how == "impact_changed":
        await plat.published(name="确认后又发布的")
    elif how == "lost_team":
        # 权限变了：离开甲队后，影响到的 Agent 不再归他管，只有平台管理员能确认
        await plat.admin.delete(f"/teams/{plat.team_a}/members/{keeper.user_id}")
        assert (await who.patch(path, body, expect=403))["code"] == "MODEL_CHANGE_NEEDS_ADMIN"
        return
    r = await who.patch(path, body, expect=409)
    assert r["code"] == "MODEL_CHANGE_CONFIRM_STALE"


async def test_old_token_cannot_be_reused_after_a_b_a(plat):
    """A 改成 B 再改回 A：配置和当初一样，但中间改过，旧凭证不能再用。"""
    await plat.published()
    d = await deployment(plat, "generic")
    path = f"/models/deployments/{d['id']}"
    old = (await plat.admin.patch(path, {"temperature": 0.3}, expect=409))["details"]["token"]
    await plat.admin.patch(path, {"name": "改个名字"})  # 不影响指纹，但改了 revision
    await plat.admin.patch(path, {"name": d["name"]})
    r = await plat.admin.patch(path, {"temperature": 0.3, "confirm_token": old}, expect=409)
    assert r["code"] == "MODEL_CHANGE_CONFIRM_STALE"


async def test_model_token_invalid_after_provider_a_b_a(plat):
    """拿到改模型的凭证后，供应商地址 A 改成 B 再改回 A：指纹和影响范围都恢复原样，旧凭证也不能用。"""
    await plat.published()
    d = await deployment(plat, "generic")
    path = f"/models/deployments/{d['id']}"
    old = (await plat.admin.patch(path, {"temperature": 0.3}, expect=409))["details"]["token"]
    p = next(x for x in (await plat.admin.get("/models/providers"))["items"] if x["id"] == d["provider_id"])
    pp = f"/models/providers/{p['id']}"
    await change_model(plat, pp, {"base_url": p["base_url"] + "/b", "api_key": KEY})
    await plat.admin.patch(pp, {"base_url": p["base_url"], "api_key": KEY})  # 改回 A：没有版本锁定 B，不用确认
    r = await plat.admin.patch(path, {"temperature": 0.3, "confirm_token": old}, expect=409)
    assert r["code"] == "MODEL_CHANGE_CONFIRM_STALE"


async def test_provider_token_invalid_after_model_a_b_a(plat):
    await plat.published()
    d = await deployment(plat, "generic")
    p = next(x for x in (await plat.admin.get("/models/providers"))["items"] if x["id"] == d["provider_id"])
    pp, change = f"/models/providers/{p['id']}", {"base_url": p["base_url"] + "/b", "api_key": KEY}
    old = (await plat.admin.patch(pp, change, expect=409))["details"]["token"]
    await change_model(plat, f"/models/deployments/{d['id']}", {"temperature": 0.3})
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"temperature": None})
    r = await plat.admin.patch(pp, change | {"confirm_token": old}, expect=409)
    assert r["code"] == "MODEL_CHANGE_CONFIRM_STALE"


async def test_token_holds_no_secrets_and_others_need_admin(plat, as_user):
    """凭证里没有配置、密钥、Agent 名字。影响到别的团队的 Agent 时，非管理员不能确认，也看不到它们是谁。"""
    import base64
    import json

    a = await plat.published(name="甲队的秘密助手")
    d = await deployment(plat, "generic")
    r = await plat.admin.patch(f"/models/deployments/{d['id']}", {"temperature": 0.3}, expect=409)
    payload = r["details"]["token"].split(".")[0]
    body = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert set(body) == {"op", "actor", "target", "change", "state", "impact", "exp"}
    assert "秘密" not in str(body) and KEY not in str(body) and "0.3" not in str(body)
    await plat.admin.post("/roles", {"code": "model_keeper", "name": "模型管理", "permissions": ["model:manage"]})
    keeper = await as_user("keeper", "model_keeper", plat.team_b, admin=plat.admin)
    r = await keeper.patch(f"/models/deployments/{d['id']}", {"temperature": 0.3}, expect=403)
    assert r["code"] == "MODEL_CHANGE_NEEDS_ADMIN" and a["name"] not in str(r)
    impact = await keeper.get(f"/models/deployments/{d['id']}/impact")
    assert impact == {"immediate": [], "potential": [], "others": True}


async def test_provider_url_change_needs_confirm(plat):
    await plat.published()
    d = await deployment(plat, "generic")
    p = next(x for x in (await plat.admin.get("/models/providers"))["items"] if x["id"] == d["provider_id"])
    await change_model(plat, f"/models/providers/{p['id']}", {"base_url": p["base_url"] + "/x", "api_key": KEY})


# ---- revision、重复发布 ----


async def test_stale_revision_is_rejected(plat):
    a = await plat.agent()
    stale = await config_of(plat, a["id"], name="第一个人改的")
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], name="第二个人改的"))
    r = await plat.admin.put(f"/agents/{a['id']}", stale, expect=409)
    assert r["code"] == "AGENT_EDIT_CONFLICT"
    assert (await plat.admin.get(f"/agents/{a['id']}"))["name"] == "第二个人改的"


async def test_two_people_publishing_the_same_revision(plat, db):
    """两个人同时发布同一份草稿，只有一个成功，只多一个版本。"""
    a = await plat.agent()
    rev = await revision(a["id"])
    body = {"expected_revision": rev}
    results = await asyncio.gather(
        *(plat.admin.http.post(f"/api/v1/agents/{a['id']}/publish", json=body) for _ in range(2))
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    n = await db.scalar(text("select count(*) from agent_version where agent_id = :a and kind = 'published'"),
                        {"a": a["id"]})  # fmt: skip
    assert n == 1


async def test_publish_bumps_revision(plat):
    """发布成功后 revision 加 1：发布前打开的编辑页面再保存，会被拒绝，要刷新后再改。"""
    a = await plat.agent()
    before = await config_of(plat, a["id"], name="发布前打开的")
    await publish(plat.admin, a["id"])
    assert await revision(a["id"]) == before["expected_revision"] + 1
    r = await plat.admin.put(f"/agents/{a['id']}", before, expect=409)
    assert r["code"] == "AGENT_EDIT_CONFLICT"


async def test_nothing_to_publish(plat):
    a = await plat.published()
    assert (await publish(plat.admin, a["id"], expect=409))["code"] == "NOTHING_TO_PUBLISH"


# ---- 版本详情、比较、恢复 ----


async def test_version_detail_hides_url_from_developers(plat, as_user):
    a = await plat.published()
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    vid = a["version"]["id"]
    mine = await dev.get(f"/agents/{a['id']}/versions/{vid}")
    assert mine["model"]["model_name"] == "deepseek-chat" and "base_url" not in mine["model"]
    assert "base_url" in (await plat.admin.get(f"/agents/{a['id']}/versions/{vid}"))["model"]
    other = await as_user("other", "agent_developer", plat.team_b, admin=plat.admin)
    await other.get(f"/agents/{a['id']}/versions/{vid}", expect=404)
    await other.get(f"/agents/{a['id']}/diff", expect=404)


async def test_diff_between_versions_and_draft(plat):
    a = await plat.published(system_prompt="第一版")
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="第二版",
                                                               tool_ids=[plat.tools["add"]]))  # fmt: skip
    d = await plat.admin.get(f"/agents/{a['id']}/diff")
    assert {c["field"] for c in d["changes"]} == {"system_prompt", "tools"}
    assert (d["base"], d["target"]) == ("v1", "草稿")
    await publish(plat.admin, a["id"])
    vs = await plat.admin.get(f"/agents/{a['id']}/versions")
    d = await plat.admin.get(f"/agents/{a['id']}/diff", params={"base": vs[1]["id"], "target": vs[0]["id"]})
    prompt = next(c for c in d["changes"] if c["field"] == "system_prompt")
    assert (prompt["before"], prompt["after"]) == ("第一版", "第二版")
    assert (await plat.admin.get(f"/agents/{a['id']}/diff", params={"base": "current"}))["changes"] == []


async def test_restore_lists_every_dependency_change(plat, db):
    """恢复预览把删掉的工具、更新过的 Skill、换了的模型都列出来；确认后跳过删掉的，线上版本不动，版本号继续往上。"""
    s = await plat.admin.post("/skills", {"code": "s1", "name": "写作", "scope": "global", "instructions": "第一版"})
    a = await plat.published(tools=["add"], skill_ids=[s["id"]], system_prompt="老版本")
    v1 = a["version"]["id"]
    # v2 去掉工具和 Skill，然后删掉 MCP 服务，更新 Skill，路由换模型
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="新版本", tool_ids=[],
                                                               skill_ids=[]))  # fmt: skip
    v2 = await publish(plat.admin, a["id"])
    await plat.admin.delete(f"/mcp-servers/{(await plat.admin.get('/mcp-servers'))['items'][0]['id']}")
    await plat.admin.patch(f"/skills/{s['id']}", {"name": "写作", "instructions": "第二版"})
    d2, _ = await new_model(plat, "m2")
    await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d2["id"]})

    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    by = {(i["kind"], i["status"]) for i in plan["items"]}
    assert ("tool", "missing") in by and ("skill", "changed") in by and ("model", "changed") in by
    model_item = next(i for i in plan["items"] if i["kind"] == "model")
    assert "m2" in model_item["detail"], "要说出实际会用哪个模型"
    # 预览之后草稿被改：要重新预览
    rev = await revision(a["id"])
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], name="中间改了一下"))
    r = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore",
                              {"expected_revision": rev, "digest": plan["digest"]}, expect=409)  # fmt: skip
    assert r["code"] == "AGENT_EDIT_CONFLICT"
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    out = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore",
                                {"expected_revision": plan["revision"], "digest": plan["digest"]})  # fmt: skip
    assert out["system_prompt"] == "老版本" and out["tool_ids"] == [] and out["skill_ids"] == [s["id"]]
    assert out["current_version_id"] == v2["id"] and out["status"] == "enabled", "线上版本不动"
    audit = await db.scalar(text("select detail from audit_log where action = 'agent.restore'"))
    assert audit["skipped"] == ["tool:demo/add"]
    v3 = await publish(plat.admin, a["id"])
    assert v3["version_no"] == 3 and v3["model"]["deployment_id"] == d2["id"]


async def test_restore_preview_stale_after_dependency_change(plat):
    s = await plat.admin.post("/skills", {"code": "s1", "name": "写作", "scope": "global", "instructions": "一"})
    a = await plat.published(skill_ids=[s["id"]])
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="改了"))
    await publish(plat.admin, a["id"])
    v1 = a["version"]["id"]
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    await plat.admin.patch(f"/skills/{s['id']}", {"name": "写作", "instructions": "二"})
    r = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore",
                              {"expected_revision": plan["revision"], "digest": plan["digest"]}, expect=409)  # fmt: skip
    assert r["code"] == "RESTORE_PREVIEW_STALE"


@pytest.mark.parametrize("how", ["model_config_again", "tool_changed_again", "lost_permission"])
async def test_restore_preview_binds_real_state_not_just_text(plat, as_user, db, how):
    """预览里已经写着“变了”，之后又变了一次：显示的文字一样，但实际状态不一样，旧预览也不能用。
    操作者失去权限后，旧预览也不能用。"""
    dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
    a = await plat.published(tools=["add"])
    v1 = a["version"]["id"]
    d = await deployment(plat, "generic")
    tool = "update tool_definition set description = :t where id = :i"
    if how == "model_config_again":
        await change_model(plat, f"/models/deployments/{d['id']}", {"temperature": 0.3})
    elif how == "tool_changed_again":
        await db.execute(text(tool), {"t": "第一次改的说明", "i": plat.tools["add"]})
        await db.commit()
    plan = await dev.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    if how == "model_config_again":
        assert ("model", "changed") in {(i["kind"], i["status"]) for i in plan["items"]}
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"temperature": 0.4})
    elif how == "tool_changed_again":
        assert ("tool", "changed") in {(i["kind"], i["status"]) for i in plan["items"]}
        await db.execute(text(tool), {"t": "第二次改的说明", "i": plat.tools["add"]})
        await db.commit()
    else:
        await set_roles(plat, dev, "member")
    body = {"expected_revision": plan["revision"], "digest": plan["digest"]}
    if how == "lost_permission":
        await dev.post(f"/agents/{a['id']}/versions/{v1}/restore", body, expect=403)
    else:
        r = await dev.post(f"/agents/{a['id']}/versions/{v1}/restore", body, expect=409)
        assert r["code"] == "RESTORE_PREVIEW_STALE"
    assert await revision(a["id"]) == plan["revision"], "草稿没被改"


@pytest.mark.parametrize("how", ["grant", "key", "capability"])
async def test_restore_preview_binds_model_usability(plat, db, how):
    """预览之后模型授权、密钥、必需能力变了：旧预览不能用；新预览把问题写出来。"""
    a = await plat.published(tools=["add"])
    v1 = a["version"]["id"]
    d = await deployment(plat, "generic")
    if how == "grant":
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"scope": "team", "team_ids": [plat.team_a]})
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    assert {i["status"] for i in plan["items"] if i["kind"] == "model"} == {"ok"}
    if how == "grant":
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"team_ids": [plat.team_b]})
    elif how == "key":
        await plat.admin.delete(f"/models/providers/{d['provider_id']}/credential")
    else:
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"capabilities": ["streaming"]})
    body = {"expected_revision": plan["revision"], "digest": plan["digest"]}
    r = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore", body, expect=409)
    assert r["code"] == "RESTORE_PREVIEW_STALE"
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    details = " ".join(i["detail"] for i in plan["items"] if i["kind"] == "model" and i["status"] == "unusable")
    want = {"grant": "没有模型授权", "key": "API Key", "capability": "tools"}[how]
    assert want in details, plan["items"]


async def test_restore_preview_survives_key_rotation(plat, db):
    """正常换密钥（密钥一直可用）不让预览过期。换密钥后连接测试结果算“旧了”，这也不算。"""
    a = await plat.published()
    v1 = a["version"]["id"]
    d = await deployment(plat, "generic")
    await mark_verified(db, d["id"], {"tools": True, "streaming": True})
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    await plat.admin.patch(f"/models/providers/{d['provider_id']}", {"api_key": KEY + "-rotated"})
    assert (await deployment(plat, "generic"))["test_state"] == "stale"
    await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore",
                          {"expected_revision": plan["revision"], "digest": plan["digest"]})  # fmt: skip


async def test_restore_refused_when_original_route_is_missing(plat, monkeypatch):
    """原路由查不到（外键让正常业务到不了这里，用服务层故障注入）：预览说明原因，确认时拒绝，
    不换成草稿现在的模型冒充恢复成功，不选默认模型，草稿和线上版本都不变。"""
    from app.core.errors import NotFound
    from app.modules.agent import versions

    a = await plat.published(system_prompt="老版本")
    v1 = a["version"]["id"]
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="现在的草稿"))
    before = await plat.admin.get(f"/agents/{a['id']}")
    real = versions.models.pin_route

    async def gone(db, route_id):
        if str(route_id) == plat.routes["generic"]:
            raise NotFound("模型路由不存在")
        return await real(db, route_id)

    monkeypatch.setattr(versions.models, "pin_route", gone)
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    assert plan["blocked"] and ("model", "missing") in {(i["kind"], i["status"]) for i in plan["items"]}
    r = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore",
                              {"expected_revision": plan["revision"], "digest": plan["digest"]}, expect=409)  # fmt: skip
    assert r["code"] == "RESTORE_ROUTE_MISSING"
    monkeypatch.undo()
    after = await plat.admin.get(f"/agents/{a['id']}")
    assert after == before, "草稿、revision、线上版本都没变"


# ---- 有效配置比较：显示名不算行为 ----


async def test_display_names_are_not_unpublished_changes(plat):
    """只改模型、供应商的显示名：不算未发布的修改，也不能因此重复发布。改温度这种真实行为配置仍然能识别。"""
    a = await plat.published()
    d = await deployment(plat, "generic")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"name": "改个显示名"})
    await plat.admin.patch(f"/models/providers/{d['provider_id']}", {"name": "供应商改名"})
    agent = await plat.admin.get(f"/agents/{a['id']}")
    assert not agent["has_unpublished_changes"] and not agent["model_changed"]
    assert (await plat.admin.get(f"/agents/{a['id']}/diff"))["changes"] == []
    assert (await publish(plat.admin, a["id"], expect=409))["code"] == "NOTHING_TO_PUBLISH"
    await change_model(plat, f"/models/deployments/{d['id']}", {"temperature": 0.3})
    agent = await plat.admin.get(f"/agents/{a['id']}")
    assert agent["has_unpublished_changes"] and agent["model_changed"]
    assert [c["field"] for c in (await plat.admin.get(f"/agents/{a['id']}/diff"))["changes"]] == ["model"]


async def test_skill_name_is_behavior(plat):
    """Skill 名字会拼进系统提示词，改名要算行为差异。"""
    s = await plat.admin.post("/skills", {"code": "s1", "name": "写作", "scope": "global", "instructions": "一"})
    a = await plat.published(skill_ids=[s["id"]])
    await plat.admin.patch(f"/skills/{s['id']}", {"name": "改名后的写作", "instructions": "一"})
    assert (await plat.admin.get(f"/agents/{a['id']}"))["has_unpublished_changes"]


# ---- Claude SDK 会话恢复 ----


@pytest.fixture
def requests_seen(monkeypatch):
    """记下交给 Runtime 的请求（交出去那一刻的值）。"""
    from app.modules.execution import executor

    seen, real = [], executor.get_runtime

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        async def run(self, req, recorder, gateway):
            seen.append({"resume": req.resume_session_id, "prompt": req.system_prompt,
                         "history": len(req.history), "model": req.model.deployment_id})  # fmt: skip
            return await self.inner.run(req, recorder, gateway)

    monkeypatch.setattr(executor, "get_runtime", lambda kind: Spy(real(kind)))
    return seen


async def test_claude_session_resumes_only_for_the_same_version_model_and_fingerprint(
    plat, as_user, worker, db, requests_seen
):
    """只有上一轮和这一轮的版本、模型、行为指纹都一样，才接着上一轮的 SDK 会话；否则用平台保存的历史新开会话，
    并且用新版本自己的系统提示词。历史缺指纹时不当作兼容。
    调试（2.3.3）：草稿没变时复用同一个调试版本，可以接着上一轮；草稿改了就是新版本，不接着旧会话。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published("claude", system_prompt="第一版提示词")
    c = await start(alice, a["id"], plat.team_a)
    first = await ask(alice, c, "一")
    second = await ask(alice, c, "二")
    assert second["status"] == "COMPLETED"
    session = await db.scalar(text("select runtime_session_id from execution where id = :e"), {"e": first["id"]})
    assert session and requests_seen[1]["resume"] == session, "同一个版本：接着上一轮的会话"

    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="第二版提示词"))
    await publish(plat.admin, a["id"])
    await ask(alice, c, "三")
    assert requests_seen[2]["resume"] is None, "换了版本：不接着旧会话"
    assert requests_seen[2]["prompt"] == "第二版提示词" and requests_seen[2]["history"] == 4, "用新版本，历史不丢"

    await ask(alice, c, "四")
    assert requests_seen[3]["resume"], "新版本的第二轮可以接着"

    tc = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    await ask(plat.admin, tc, "调试一")
    await ask(plat.admin, tc, "调试二")
    assert requests_seen[-1]["resume"], "草稿没变：复用同一个调试版本，接着上一轮"
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="第三版提示词"))
    await ask(plat.admin, tc, "调试三")
    assert requests_seen[-1]["resume"] is None, "草稿改了：新的调试版本，不接着旧会话"
    assert requests_seen[-1]["prompt"] == "第三版提示词" and requests_seen[-1]["history"] == 4


@pytest.mark.parametrize("change", ["model_fingerprint = NULL", "model_fingerprint = repeat('0', 64)", "model_id"])
async def test_claude_session_not_resumed_when_previous_run_differs(plat, as_user, worker, db, requests_seen, change):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published("claude")
    c = await start(alice, a["id"], plat.team_a)
    first = await ask(alice, c, "一")
    if change == "model_id":
        other, _ = await new_model(plat, "claude-other")
        change = f"model_id = '{other['id']}'"
    await db.execute(text(f"update execution set {change} where id = :e"), {"e": first["id"]})  # noqa: S608
    await db.commit()
    done = await ask(alice, c, "二")
    assert done["status"] == "COMPLETED" and requests_seen[-1]["resume"] is None
    assert requests_seen[-1]["history"] == 2, "用平台保存的历史新开会话"


# ---- 各个执行入口用哪个版本 ----


async def test_entry_points_use_the_documented_version(plat, as_user, worker, db):
    """普通会话（含历史会话）发消息、重新执行：用 Agent 当前的线上版本和它锁定的模型。
    调试会话每发一次，都按当前草稿检查；有效配置没变就复用上一个调试版本，变了就生成新的，并锁定模型。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published(system_prompt="第一版")
    c = await start(alice, a["id"], plat.team_a)
    first = await ask(alice, c, "你好")
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="第二版"))
    v2 = await publish(plat.admin, a["id"])
    second = await ask(alice, c, "历史会话里再问")
    again = await wait_done(alice, (await alice.post(f"/conversations/{c}/rerun"))["id"])
    runs = [await plat.admin.get(f"/executions/{x['id']}") for x in (first, second, again)]
    assert [r["agent_version_no"] for r in runs] == [1, 2, 2]
    assert runs[1]["model_trace"]["fingerprint"] == v2["model"]["fingerprint"] == runs[2]["model_trace"]["fingerprint"]

    tc = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    debug = [await plat.admin.get(f"/executions/{(await ask(plat.admin, tc, x))['id']}") for x in ("一", "二")]
    assert debug[0]["agent_version_id"] == debug[1]["agent_version_id"], "草稿没变：复用调试版本"
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="第三版"))
    debug.append(await plat.admin.get(f"/executions/{(await ask(plat.admin, tc, '三'))['id']}"))
    assert debug[2]["agent_version_id"] != debug[1]["agent_version_id"], "草稿改了：按当前草稿重新生成"
    for r in debug:
        pin = await pin_row(db, r["agent_version_id"])
        assert pin["source"] == "test" and pin["fingerprint"] == r["model_trace"]["fingerprint"]


# ---- 执行追溯 ----


async def test_execution_trace_records_actual_config(plat, as_user, worker):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    done = await ask(alice, await start(alice, a["id"], plat.team_a), "你好")
    trace = (await plat.admin.get(f"/executions/{done['id']}"))["model_trace"]
    pinned = (await plat.admin.get(f"/agents/{a['id']}/versions/{a['version']['id']}"))["model"]
    assert trace["fingerprint"] == pinned["fingerprint"] and trace["fp_version"] == 1
    assert trace["model_name"] == "deepseek-chat" and trace["api_protocol"] == "openai_chat"
    assert trace["timeout_seconds"] and "base_url" in trace
    mine = (await alice.get(f"/executions/{done['id']}"))["model_trace"]
    assert "base_url" not in mine and KEY not in str(mine)


# ---- 数据库约束 ----


async def test_pin_rows_are_immutable_and_required(plat, db):
    a = await plat.published()
    conn = await raw()
    try:
        for sql in ("update agent_version_model set fingerprint = 'x' where version_id = $1",
                    "delete from agent_version_model where version_id = $1"):  # fmt: skip
            with pytest.raises(Exception, match="immutable"):
                await conn.execute(sql, uuid.UUID(a["version"]["id"]))
        # 插版本不插锁定记录：提交时被拦下
        tx = conn.transaction()
        await tx.start()
        from test_agent_security_fixes import NEW_VERSION

        await conn.fetchval(NEW_VERSION.replace(", 2,", ", 9,"), uuid.UUID(a["id"]), uuid.UUID(plat.routes["generic"]))
        with pytest.raises(Exception, match="no model pin"):
            await tx.commit()
    finally:
        await conn.close()


# ---- 真实数据库并发 ----


async def test_model_change_waits_for_publish_and_counts_it(plat):
    """有人正在发布（对模型和供应商加了共享锁），改模型要等它提交，算影响时也要算上新发布的版本。"""
    d = await deployment(plat, "generic")
    a = await plat.agent(name="正在发布的")
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        await conn.execute("select id from model_deployment where id = $1 for share", uuid.UUID(d["id"]))
        await conn.execute("select id from model_provider where id = $1 for share", uuid.UUID(d["provider_id"]))
        from test_agent_security_fixes import NEW_VERSION

        aid, route = uuid.UUID(a["id"]), uuid.UUID(plat.routes["generic"])
        v = await conn.fetchval(NEW_VERSION.replace(", 2,", ", 1,"), aid, route)
        await pin_version(conn, v, route)
        await conn.execute("update agent_definition set current_version_id = $1, status = 'enabled' where id = $2",
                           v, aid)  # fmt: skip
        change = asyncio.create_task(
            plat.admin.patch(f"/models/deployments/{d['id']}", {"temperature": 0.3}, expect=409)
        )
        await asyncio.sleep(0.5)
        assert not change.done(), "改模型要等发布结束"
        await tx.commit()
        r = await change
    finally:
        await conn.close()
    assert "正在发布的" in {x["name"] for x in r["details"]["immediate"]}


async def test_provider_change_waits_for_publish(plat):
    d = await deployment(plat, "generic")
    p = next(x for x in (await plat.admin.get("/models/providers"))["items"] if x["id"] == d["provider_id"])
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        await conn.execute("select id from model_provider where id = $1 for share", uuid.UUID(p["id"]))
        change = asyncio.create_task(plat.admin.patch(f"/models/providers/{p['id']}",
                                                      {"base_url": p["base_url"] + "/x", "api_key": KEY}))  # fmt: skip
        await asyncio.sleep(0.5)
        assert not change.done(), "改供应商要等正在进行的发布"
        await tx.commit()
        await change
    finally:
        await conn.close()


async def test_publish_waits_for_model_change_and_pins_new_config(plat, db):
    """有人正在改模型（锁住了模型），这时发布要等它提交，锁定的是改完以后的配置。"""
    d = await deployment(plat, "generic")
    a = await plat.agent()
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        await conn.execute("select id from model_deployment where id = $1 for update", uuid.UUID(d["id"]))
        await conn.execute("update model_deployment set temperature = 0.9 where id = $1", uuid.UUID(d["id"]))
        pub = asyncio.create_task(publish(plat.admin, a["id"]))
        await asyncio.sleep(0.5)
        assert not pub.done(), "发布要等改模型结束"
        await tx.commit()
        v = await pub
    finally:
        await conn.close()
    assert (await pin_row(db, v["id"]))["config"]["temperature"] == 0.9


async def test_publish_waits_for_provider_change_and_pins_new_url(plat, db):
    """有人正在改供应商的接口地址（锁住了供应商），这时发布要等它提交，锁定的是新地址。"""
    d = await deployment(plat, "generic")
    a = await plat.agent()
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        pid = uuid.UUID(d["provider_id"])
        await conn.execute("select id from model_provider where id = $1 for update", pid)
        await conn.execute("update model_provider set base_url = base_url || '/new' where id = $1", pid)
        pub = asyncio.create_task(publish(plat.admin, a["id"]))
        await asyncio.sleep(0.5)
        assert not pub.done(), "发布要等改供应商结束"
        await tx.commit()
        v = await pub
    finally:
        await conn.close()
    assert (await pin_row(db, v["id"]))["config"]["base_url"].endswith("/new")


async def test_restore_waits_for_edit_in_progress(plat):
    a = await plat.published()
    await plat.admin.put(f"/agents/{a['id']}", await config_of(plat, a["id"], system_prompt="改了"))
    await publish(plat.admin, a["id"])
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{a['version']['id']}/restore-preview")
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        aid = uuid.UUID(a["id"])
        await conn.execute("select id from agent_definition where id = $1 for update", aid)
        await conn.execute("update agent_definition set revision = revision + 1 where id = $1", aid)
        task = asyncio.create_task(plat.admin.post(
            f"/agents/{a['id']}/versions/{a['version']['id']}/restore",
            {"expected_revision": plan["revision"], "digest": plan["digest"]}, expect=409))  # fmt: skip
        await asyncio.sleep(0.5)
        assert not task.done(), "恢复要等编辑结束"
        await tx.commit()
        assert (await task)["code"] == "AGENT_EDIT_CONFLICT"
    finally:
        await conn.close()


async def test_model_change_waits_for_provider_change_and_binds_its_revision(plat):
    """改模型时给供应商加共享锁：正在改供应商（比如清除密钥，只锁供应商）时要等它提交；
    提交后供应商 revision 变了，之前拿到的改模型凭证失效。"""
    await plat.published()
    d = await deployment(plat, "generic")
    path = f"/models/deployments/{d['id']}"
    token = (await plat.admin.patch(path, {"temperature": 0.3}, expect=409))["details"]["token"]
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        pid = uuid.UUID(d["provider_id"])
        await conn.execute("select id from model_provider where id = $1 for update", pid)
        await conn.execute("update model_provider set revision = revision + 1 where id = $1", pid)
        task = asyncio.create_task(plat.admin.patch(path, {"temperature": 0.3, "confirm_token": token}, expect=409))
        await asyncio.sleep(0.5)
        assert not task.done(), "改模型要等正在进行的供应商修改"
        await tx.commit()
        assert (await task)["code"] == "MODEL_CHANGE_CONFIRM_STALE"
    finally:
        await conn.close()


async def test_restore_waits_for_change_to_an_unusable_tool(plat, db):
    """恢复时给版本引用的所有工具加共享锁，包括现在不可用的：工具正在被改时要等它提交，提交后旧预览过期。"""
    a = await plat.published(tools=["add"])
    v1 = a["version"]["id"]
    tid = uuid.UUID(plat.tools["add"])
    await db.execute(text("update tool_definition set enabled = false where id = :t"), {"t": tid})
    await db.commit()
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    assert ("tool", "unusable") in {(i["kind"], i["status"]) for i in plan["items"]}
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        await conn.execute("update tool_definition set description = '同步中改了说明' where id = $1", tid)
        task = asyncio.create_task(plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore",
                                                   {"expected_revision": plan["revision"], "digest": plan["digest"]},
                                                   expect=409))  # fmt: skip
        await asyncio.sleep(0.5)
        assert not task.done(), "恢复要等工具改完"
        await tx.commit()
        assert (await task)["code"] == "RESTORE_PREVIEW_STALE"
    finally:
        await conn.close()


async def test_restore_waits_for_change_to_an_unusable_skill(plat, db):
    """恢复时给版本引用的所有 Skill 加共享锁，包括现在不可用的：Skill 正在被改时要等它提交，提交后旧预览过期。"""
    s = await plat.admin.post("/skills", {"code": "s1", "name": "写作", "scope": "global", "instructions": "一"})
    a = await plat.published(skill_ids=[s["id"]])
    v1 = a["version"]["id"]
    sid = uuid.UUID(s["id"])
    await db.execute(text("update skill_definition set status = 'disabled' where id = :s"), {"s": sid})
    await db.commit()
    plan = await plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore-preview")
    assert ("skill", "unusable") in {(i["kind"], i["status"]) for i in plan["items"]}
    conn = await raw()
    try:
        tx = conn.transaction()
        await tx.start()
        await conn.execute("update skill_definition set status = 'enabled' where id = $1", sid)
        task = asyncio.create_task(plat.admin.post(f"/agents/{a['id']}/versions/{v1}/restore",
                                                   {"expected_revision": plan["revision"], "digest": plan["digest"]},
                                                   expect=409))  # fmt: skip
        await asyncio.sleep(0.5)
        assert not task.done(), "恢复要等 Skill 改完"
        await tx.commit()
        assert (await task)["code"] == "RESTORE_PREVIEW_STALE"
    finally:
        await conn.close()


async def test_pinned_model_cannot_be_deleted(plat):
    await plat.published()
    d2, r2 = await new_model(plat, "spare")
    b = await plat.published(model_route_id=r2["id"])
    await plat.admin.delete(f"/models/routes/{r2['id']}", expect=409)
    r = await plat.admin.delete(f"/models/deployments/{d2['id']}", expect=409)
    assert "锁定" in r["message"] and b["id"]


async def test_debug_snapshot_pins_model(plat, db):
    a = await plat.agent()
    c = (await plat.admin.post("/conversations/test", {"agent_id": a["id"]}))["id"]
    body = await debug_body(c, "你好")
    vid = (await plat.admin.post(f"/conversations/{c}/messages", body))["execution"]["agent_version_id"]
    row = await pin_row(db, vid)
    assert (row["source"], row["state"]) == ("test", "pinned")
    assert await status_of(plat, a["id"]) == "draft"


# ---- 迁移 0008 ----


async def test_migration_0008():
    """升级前检查、补记锁定、失败整体撤回、不可变保护、回退只在不改变行为时允许。只用合成数据。"""
    import os
    import subprocess
    import sys

    import asyncpg
    from conftest import BACKEND, BASE
    from test_agent_lifecycle import OLD_DATA

    root, name = BASE.replace("+asyncpg", ""), "aap_test_mig8"
    admin = await asyncpg.connect(root + "/postgres")
    await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    await admin.execute(f"CREATE DATABASE {name}")

    def alembic(*args):
        env = os.environ | {"AAP_DATABASE_URL": f"{BASE}/{name}"}
        return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True,
                              text=True)  # fmt: skip

    route = "00000000-0000-0000-0000-000000000005"

    async def agent(m, code, status, kind="published"):
        a = await m.fetchval(
            """INSERT INTO agent_definition (id, team_id, code, name, description, runtime_type, system_prompt,
               max_turns, permission_policy, status) VALUES (gen_random_uuid(),
               '00000000-0000-0000-0000-000000000002', $1, $1, '', 'generic', '', 10, 'tool_default', 'draft')
               RETURNING id""", code)  # fmt: skip
        v = await m.fetchval(
            """INSERT INTO agent_version (id, agent_id, kind, version_no, runtime_type, model_route_id,
               system_prompt, max_turns, permission_policy, tools, skills, release_note)
               VALUES (gen_random_uuid(), $1, $2, $3, 'generic', $4, '提示词', 10, 'tool_default', '[]', '[]', '')
               RETURNING id""", a, kind, 1 if kind == "published" else 0, uuid.UUID(route))  # fmt: skip
        if status != "draft":
            await m.execute("UPDATE agent_definition SET current_version_id = $1, status = $2 WHERE id = $3",
                            v, status, a)  # fmt: skip
        return a, v

    try:
        assert alembic("upgrade", "0007").returncode == 0
        m = await asyncpg.connect(f"{root}/{name}")
        await m.execute(OLD_DATA)
        on, on_v = await agent(m, "on", "enabled")
        await agent(m, "off", "disabled")
        _, test_v = await agent(m, "dbg", "draft", kind="test")
        versions_md5 = "SELECT md5(string_agg(t::text, ',' ORDER BY id)) FROM agent_version t"
        before = await m.fetchval(versions_md5)

        # 启用的 Agent 用着停用的路由：升级后会恢复可用，所以拒绝
        await m.execute("UPDATE model_route SET status = 'disabled'")
        r = alembic("upgrade", "0008")
        assert r.returncode != 0 and "路由已经停用" in r.stderr
        await m.execute("UPDATE model_route SET status = 'enabled'")

        # 还有没结束的任务：拒绝
        uid = await m.fetchval("""INSERT INTO sys_user (id, username, display_name, password_hash, status,
            must_change_password) VALUES (gen_random_uuid(), 'u', 'u', 'x', 'active', false) RETURNING id""")
        conv = await m.fetchval("""INSERT INTO conversation (id, title, agent_id, user_id, team_id, is_test, status)
            VALUES (gen_random_uuid(), 't', $1, $2, '00000000-0000-0000-0000-000000000002', false, 'active')
            RETURNING id""", on, uid)  # fmt: skip
        msg = await m.fetchval(
            """INSERT INTO message (id, conversation_id, seq, role, content, superseded)
            VALUES (gen_random_uuid(), $1, 1, 'user', 'x', false) RETURNING id""",
            conv,
        )
        await m.execute("""INSERT INTO execution (id, conversation_id, user_message_id, agent_id, agent_version_id,
            runtime_type, model_id, user_id, team_id, status, input_tokens, output_tokens) VALUES (gen_random_uuid(),
            $1, $2, $3, $4, 'generic', '00000000-0000-0000-0000-000000000004', $5,
            '00000000-0000-0000-0000-000000000002', 'QUEUED', 0, 0)""", conv, msg, on, on_v, uid)  # fmt: skip
        r = alembic("upgrade", "0008")
        assert r.returncode != 0 and "没结束的任务" in r.stderr
        await m.execute("UPDATE execution SET status = 'COMPLETED'")

        # 做到最后一步才失败：前面建的表、补记的数据、加的列全部撤回
        await m.execute(
            "CREATE FUNCTION aap_require_version_model() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NULL; END'"
        )
        r = alembic("upgrade", "0008")
        assert r.returncode != 0
        assert await m.fetchval("SELECT version_num FROM alembic_version") == "0007"
        assert await m.fetchval("SELECT to_regclass('agent_version_model')") is None
        assert await m.fetchval("SELECT count(*) FROM information_schema.columns WHERE column_name = 'revision'") == 0
        await m.execute("DROP FUNCTION aap_require_version_model()")

        assert alembic("upgrade", "0008").returncode == 0
        pins = await m.fetch("SELECT * FROM agent_version_model ORDER BY created_at")
        assert len(pins) == 3 and {p["source"] for p in pins} == {"migration"}
        assert {p["state"] for p in pins} == {"pinned"} and await m.fetchval(versions_md5) == before
        assert "升级时" in (await m.fetchval("SELECT config->>'note' FROM agent_version_model LIMIT 1"))
        assert await m.fetchval("SELECT count(*) FROM agent_version_model WHERE version_id = $1", test_v) == 1

        # 没有新动作时可以回退，回退后版本不变；再升级回来
        assert alembic("downgrade", "0007").returncode == 0
        assert await m.fetchval(versions_md5) == before
        assert alembic("upgrade", "0008").returncode == 0

        # 回退会改变行为时拒绝：模型配置改过、路由换了模型
        for change, undo in (
            ("UPDATE model_deployment SET temperature = 0.7", "UPDATE model_deployment SET temperature = NULL"),
            ("UPDATE model_route SET deployment_id = '00000000-0000-0000-0000-000000000009'", None),
        ):
            if undo is None:
                await m.execute("""INSERT INTO model_deployment (id, provider_id, name, model_name, model_type,
                    capabilities, status, scope) VALUES ('00000000-0000-0000-0000-000000000009',
                    '00000000-0000-0000-0000-000000000003', 'm2', 'm2', 'chat', '[]', 'enabled', 'global')""")
                undo = "UPDATE model_route SET deployment_id = '00000000-0000-0000-0000-000000000004'"
            await m.execute(change)
            r = alembic("downgrade", "0007")
            assert r.returncode != 0 and "不能回退" in r.stderr
            assert await m.fetchval("SELECT version_num FROM alembic_version") == "0008"
            await m.execute(undo)

        # 升级后停用了路由：已发布版本照常运行；回退后会重新看路由，启用的会停下、停用的不能再启用，拒绝。
        # 升级后运行过的任务：回退会丢掉它们的模型追溯，拒绝
        for change, undo, why in (
            ("UPDATE model_route SET status = 'disabled'", "UPDATE model_route SET status = 'enabled'", "停用的路由"),
            ("UPDATE model_route SET status = 'disabled'; UPDATE agent_definition SET status = 'disabled' "
             "WHERE id = '" + str(on) + "'",
             "UPDATE model_route SET status = 'enabled'; UPDATE agent_definition SET status = 'enabled' "
             "WHERE id = '" + str(on) + "'", "停用的路由"),
            ("UPDATE execution SET model_fingerprint = repeat('a', 64), model_fp_version = 1",
             "UPDATE execution SET model_fingerprint = NULL, model_fp_version = NULL", "升级后运行过的任务"),
        ):  # fmt: skip
            await m.execute(change)
            r = alembic("downgrade", "0007")
            assert r.returncode != 0 and why in r.stderr, r.stderr[-500:]
            assert await m.fetchval("SELECT version_num FROM alembic_version") == "0008"
            await m.execute(undo)
        assert await m.fetchval("SELECT count(*) FROM agent_version_model") == 3, "拒绝回退时什么都没删"

        # 升级后又发布了新版本：回退会丢掉它锁定的模型，拒绝
        async with m.transaction():
            a2, v2 = await agent(m, "new", "draft")
            await m.execute("""INSERT INTO agent_version_model (version_id, deployment_id, route_id, source, state,
                fp_version, fingerprint, config) SELECT $1, deployment_id, route_id, 'publish', 'pinned', 1,
                fingerprint, '{}' FROM agent_version_model WHERE version_id = $2""", v2, on_v)  # fmt: skip
        r = alembic("downgrade", "0007")
        assert r.returncode != 0 and "升级后发布或调试过的版本" in r.stderr
        await m.close()
    finally:
        await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await admin.close()
