"""2.2 模型中心：配置、密钥、授权、测试连接、错误分类、参数和超时。"""

import asyncio
import json
import logging
import os
import uuid

import httpx2
import pytest
from conftest import PASSWORD
from model_kit import check, error, get_model, hang, html, model, provider, upstream
from platform_kit import ask, revision, send, start, wait_done
from sqlalchemy import select, text

from app.adapters.claude import runtime as claude_runtime
from app.adapters.claude.relay import ModelRelay
from app.core.config import Settings, get_settings
from app.modules.model import service
from app.modules.model.models import ModelCredential

PTYPES = ["anthropic", "openai_compatible"]
ODD_KEY = "zhipu.9f8e7d6c5b4a.ODDKEY"  # 不是 sk- 开头的密钥，靠格式认不出来


async def dump(admin, *extra):
    """管理员能看到的全部相关内容。"""
    out = list(extra)
    for p in ("/models/providers", "/models/deployments", "/models/routes", "/audit-logs"):
        out.append(await admin.get(p, params={"size": 100}))
    return json.dumps(out, ensure_ascii=False)


# ---- 配置 ----


async def test_protocol_and_runtime(admin):
    expected = {
        "anthropic": ("anthropic_messages", "claude"),
        "openai": ("openai_chat", "generic"),
        "deepseek": ("openai_chat", "generic"),
        "openai_compatible": ("openai_chat", "generic"),
        "local": ("openai_chat", "generic"),
    }
    for t, (proto, runtime) in expected.items():
        p, d = await model(admin, "https://api.deepseek.com", t)
        assert (p["api_protocol"], d["runtime_type"]) == (proto, runtime)
    # 没实现的协议和没验证的组合都不能选
    body = {"name": "x", "provider_type": "deepseek", "base_url": "https://api.deepseek.com"}
    await admin.post("/models/providers", body | {"api_protocol": "openai_responses"}, expect=422)
    await admin.post("/models/providers", body | {"api_protocol": "anthropic_messages"}, expect=400)


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_output_tokens", 1),
        ("max_output_tokens", 10**9),
        ("temperature", -1),
        ("temperature", 3),
        ("timeout_seconds", 1),
        ("timeout_seconds", 99999),
        ("capabilities", ["fly"]),
        ("scope", "everyone"),
        ("api_key", "sk-x"),
        ("base_url", "https://evil.com"),
        ("extra_headers", {"Authorization": "x"}),
        ("extra_body", {"stream": False}),
        ("verified_capabilities", {"tools": True}),
        ("provider_id", str(uuid.uuid4())),
    ],
)
async def test_bad_or_protected_fields_rejected(admin, field, value):
    _, d = await model(admin, "https://api.deepseek.com")
    await admin.patch(f"/models/deployments/{d['id']}", {field: value}, expect=422)


async def test_params_set_and_cleared(admin):
    _, d = await model(admin, "https://api.deepseek.com", max_output_tokens=100, temperature=0.5, timeout_seconds=60)
    url = f"/models/deployments/{d['id']}"
    d = await admin.patch(url, {"name": "新名字"})
    assert (d["max_output_tokens"], d["temperature"], d["timeout_seconds"]) == (100, 0.5, 60)
    d = await admin.patch(url, {"temperature": None, "timeout_seconds": None})
    assert (d["max_output_tokens"], d["temperature"], d["timeout_seconds"]) == (100, None, None)


async def test_unsupported_temperature_rejected(admin):
    _, d = await model(admin, "https://api.anthropic.com", "anthropic")
    await admin.patch(f"/models/deployments/{d['id']}", {"temperature": 0.2}, expect=400)
    _, d = await model(admin, "https://api.deepseek.com", temperature=0.2)
    await admin.patch(f"/models/deployments/{d['id']}", {"model_type": "reasoning"}, expect=400)
    assert (await get_model(admin, d))["model_type"] == "chat"


async def test_filters(admin):
    p, d = await model(admin, "https://api.deepseek.com")
    p2, _ = await model(admin, "https://api.anthropic.com", "anthropic")
    await admin.patch(f"/models/providers/{p['id']}", {"status": "disabled"})

    async def ids(path, **q):
        return [x["id"] for x in (await admin.get(path, params=q))["items"]]

    assert await ids("/models/providers", status="disabled") == [p["id"]]
    assert await ids("/models/providers", provider_type="anthropic") == [p2["id"]]
    assert await ids("/models/deployments", provider_id=p["id"]) == [d["id"]]


async def test_used_model_is_protected(plat, worker, as_user):
    """有执行记录的模型不能改名换身份；用着的路由不能换成另一种 Runtime。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published("generic")
    await ask(alice, await start(alice, a["id"], plat.team_a), "你好")
    models = {d["name"]: d for d in (await plat.admin.get("/models/deployments"))["items"]}
    url = f"/models/deployments/{models['generic']['id']}"
    await plat.admin.patch(url, {"model_name": "other"}, expect=409)
    await plat.admin.patch(url, {"model_name": "deepseek-chat", "name": "新显示名"})
    route = f"/models/routes/{plat.routes['generic']}"
    await plat.admin.patch(route, {"deployment_id": models["claude"]["id"]}, expect=409)
    for path in (url, route, f"/models/providers/{models['generic']['provider_id']}"):
        await plat.admin.delete(path, expect=409)


# ---- 密钥 ----


async def test_key_keep_replace_clear(admin, db):
    async def stored():
        return await db.scalar(select(ModelCredential.ciphertext).execution_options(populate_existing=True))

    p = await provider(admin, "https://api.deepseek.com", key=ODD_KEY)
    url = f"/models/providers/{p['id']}"
    first = await stored()
    assert ODD_KEY not in first
    for keep in ({"name": "a"}, {"name": "b", "api_key": None}, {"status": "disabled"}):
        assert (await admin.patch(url, keep))["has_credential"]
        await db.rollback()
        assert await stored() == first, keep
    await admin.patch(url, {"api_key": ""}, expect=422)
    await admin.patch(url, {"api_key": ODD_KEY + "2"})
    await db.rollback()
    assert await stored() not in (None, first)
    r = await admin.delete(url + "/credential")
    assert not r["has_credential"] and r["api_key_masked"] is None
    await db.rollback()
    assert await stored() is None
    await admin.delete(url + "/credential", expect=404)
    logs = (await admin.get("/audit-logs", params={"size": 100}))["items"]
    actions = [(x["action"], x["detail"].get("change")) for x in logs if x["action"].startswith("model_credential")]
    assert actions[::-1] == [
        ("model_credential.set", "create"),
        ("model_credential.set", "replace"),
        ("model_credential.clear", None),
    ]
    text_ = await dump(admin, p, r)
    assert ODD_KEY not in text_ and first not in text_ and "ciphertext" not in text_ and "fingerprint" not in text_


@pytest.mark.parametrize("bad", ["has space", "line\nbreak", "中文密钥", "tab\tkey"])
async def test_key_format(admin, bad):
    body = {"name": "x", "provider_type": "openai", "base_url": "https://api.deepseek.com", "api_key": bad}
    r = await admin.post("/models/providers", body, expect=422)
    assert bad not in json.dumps(r, ensure_ascii=False)


async def test_changing_url_never_reuses_key(admin):
    """换地址不给新密钥就拒绝；没存过密钥的本地模型可以直接换。"""
    with upstream() as old, upstream() as new:
        p, d = await model(admin, old.url, key="sk-old-secret-0001")
        url = f"/models/providers/{p['id']}"
        for body in ({"base_url": new.url + "/v1"}, {"base_url": new.url + "/v1", "api_key": None}):
            await admin.patch(url, body, expect=400)
        await admin.patch(url, {"base_url": new.url + "/v1", "api_key": "sk-new-secret-0002"})
        await check(admin, d)
        assert {r["key"] for r in new.seen} == {"sk-new-secret-0002"} and not old.seen
        p2 = await provider(admin, old.url, "local", key=None)
        await admin.patch(f"/models/providers/{p2['id']}", {"base_url": new.url + "/v1"})


async def test_concurrent_edit_never_pairs_new_key_with_old_url(admin, db):
    """一个人换地址和密钥时，同时读取只会得到“旧地址+旧密钥”或“新地址+新密钥”。"""
    p, d = await model(admin, "https://api.deepseek.com", key="sk-pair-A-000001")
    seen, stop = set(), False

    async def reader():
        from app.db.session import get_sessionmaker

        while not stop:
            async with get_sessionmaker()() as s:
                m = service._resolve(*await service._load(s, uuid.UUID(d["id"])))
                seen.add((m.base_url, m.api_key))

    tasks = [asyncio.create_task(reader()) for _ in range(3)]
    for i in range(15):
        host, key = (
            ("api.anthropic.com", "sk-pair-B-000001") if i % 2 == 0 else ("api.deepseek.com", "sk-pair-A-000001")
        )
        await admin.patch(f"/models/providers/{p['id']}", {"base_url": f"https://{host}/v1", "api_key": key})
    stop = True
    await asyncio.gather(*tasks)
    assert seen <= {
        ("https://api.deepseek.com/v1", "sk-pair-A-000001"),
        ("https://api.anthropic.com/v1", "sk-pair-B-000001"),
    }


@pytest.mark.parametrize("ptype", PTYPES)
async def test_provider_echoing_key_leaks_nothing(admin, ptype, caplog):
    """供应商把密钥写进错误里，接口、审计和日志都不能出现。"""
    with upstream(lambda r: error(400, f"bad key {ODD_KEY} in request")) as up:
        _, d = await model(admin, up.url, ptype, key=ODD_KEY)
        with caplog.at_level(logging.DEBUG):
            r = await check(admin, d)
        assert (r["ok"], r["code"]) == (False, "MODEL_BAD_REQUEST")
        logs = " ".join(json.dumps({**x.__dict__, "m": x.getMessage()}, default=str) for x in caplog.records)
        assert ODD_KEY not in await dump(admin, r) and ODD_KEY not in logs
        assert "bad key" in logs, "日志要留下脱敏后的诊断信息"


@pytest.mark.parametrize("rt,ptype", [("generic", "openai_compatible"), ("claude", "anthropic")])
async def test_runtime_error_hides_key_and_keeps_code(plat, worker, as_user, rt, ptype):
    with upstream(lambda r: error(400, f"oops {ODD_KEY} 用户的原话", "invalid_request_error")) as up:
        _, d = await model(plat.admin, up.url, ptype, key=ODD_KEY)
        await plat.admin.patch(f"/models/routes/{plat.routes[rt]}", {"deployment_id": d["id"]})
        alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
        a = await plat.published(rt)
        e = await ask(alice, await start(alice, a["id"], plat.team_a), "你好")
        assert (e["status"], e["error_code"]) == ("FAILED", "MODEL_BAD_REQUEST"), e
        assert ODD_KEY not in json.dumps(e) and "oops" in e["error_message"], "本人能看到脱敏后的原因"
        seen = await plat.admin.get(f"/executions/{e['id']}")
        calls = await plat.admin.get(f"/executions/{e['id']}/model-calls")
        assert seen["error_message"] == "模型不支持这些参数或内容"
        assert "用户的原话" not in json.dumps([seen, calls], ensure_ascii=False)


async def test_parallel_models_never_mix_keys(plat, worker, as_user):
    """两种 Runtime、多个模型同时跑，每个请求只带自己的密钥。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    with upstream() as up:
        jobs, pairs = [], {}
        for i in range(4):
            rt, ptype = ("claude", "anthropic") if i == 0 else ("generic", "openai_compatible")
            key = f"sk-own-key-{i}-000000"
            p = await provider(plat.admin, up.url, ptype, key=key)
            name = f"claude-opus-5-5-{i}" if i == 0 else f"model-{i}"
            body = {"provider_id": p["id"], "name": name, "model_name": name, "scope": "global"}
            d = await plat.admin.post("/models/deployments", body)
            r = await plat.admin.post("/models/routes", {"code": f"r{i}", "name": name, "deployment_id": d["id"]})
            a = await plat.published(rt, model_route_id=r["id"])
            pairs[name] = key
            jobs += [await start(alice, a["id"], plat.team_a) for _ in range(2)]
        done = await asyncio.gather(*(ask(alice, c, "你好") for c in jobs))
        assert {e["status"] for e in done} == {"COMPLETED"}
        main = [r for r in up.seen if r["body"].get("model") in pairs]
        assert len({r["body"]["model"] for r in main}) == 4
        for r in main:
            assert r["key"] == pairs[r["body"]["model"]], r["body"]["model"]


async def test_missing_key(admin):
    p, d = await model(admin, "https://api.deepseek.com", "deepseek")
    await admin.delete(f"/models/providers/{p['id']}/credential")
    r = await admin.post(f"/models/deployments/{d['id']}/test", expect=400)
    assert r["code"] == "MODEL_NO_CREDENTIAL"
    with upstream() as up:  # 本地模型可以没有密钥，也不会带上别处的密钥
        _, d = await model(admin, up.url, "local", key=None)
        assert (await check(admin, d))["ok"] and {r["key"] for r in up.seen} == {"not-needed"}


# ---- Claude 子进程 ----


async def test_claude_process_never_gets_real_key(plat, worker, as_user, monkeypatch):
    envs = []
    real = claude_runtime.build_env

    def spy(req, home):
        envs.append(real(req, home))
        return envs[-1]

    monkeypatch.setattr(claude_runtime, "build_env", spy)
    monkeypatch.setenv("AAP_FAKE_SECRET", "platform-secret-value")
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    with upstream() as up:
        _, d = await model(
            plat.admin, up.url, "anthropic", key="sk-real-key-000001", max_output_tokens=4321, capabilities=["tools"]
        )
        await plat.admin.patch(f"/models/routes/{plat.routes['claude']}", {"deployment_id": d["id"]})
        a = await plat.published("claude", ["add"])
        c = await start(alice, a["id"], plat.team_a)
        e = await ask(alice, c, "add 2 40")
        assert e["status"] == "COMPLETED" and "42" in e["result"], e
        blob = json.dumps(envs)
        platform = [os.environ[f"AAP_{k}"] for k in ("ENCRYPTION_KEYS", "DATABASE_URL", "REDIS_URL")]
        for secret in ("sk-real-key-000001", up.url, "platform-secret-value", *platform):
            assert secret not in blob
        assert envs[0]["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:")
        assert {r["key"] for r in up.seen} == {"sk-real-key-000001"}
        assert all("relay-" not in json.dumps(r["headers"]) for r in up.seen)
        assert {r["body"]["max_tokens"] for r in up.seen if r["path"] == "/v1/messages"} == {4321}


def resolved(url, **kw):
    base = {
        "deployment_id": uuid.uuid4(), "model_name": "m", "provider_type": "anthropic", "base_url": url,
        "api_key": "sk-real-key-000001", "api_protocol": "anthropic_messages", "timeout_seconds": 10,
    }  # fmt: skip
    return service.ResolvedModel(**base | kw)


async def test_relay_needs_token_and_limits_paths():
    with upstream() as up:
        async with ModelRelay(resolved(up.url)) as relay, httpx2.AsyncClient(trust_env=False) as c:
            body = {"model": "m", "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]}
            for h in ({}, {"x-api-key": "wrong"}, {"x-api-key": "sk-real-key-000001"}):
                assert (await c.post(relay.url + "/v1/messages", json=body, headers=h)).status_code == 401
            assert not up.seen
            ok = {"x-api-key": relay.token, "cookie": "a=b"}
            assert (await c.post(relay.url + "/v1/messages?beta=true", json=body, headers=ok)).status_code == 200
            assert (await c.post(relay.url + "/v1/files", json=body, headers=ok)).status_code == 404
            assert (await c.get(relay.url + "/v1/messages", headers=ok)).status_code == 405
            assert len(up.seen) == 1 and "cookie" not in up.seen[0]["headers"]
            url = relay.url
        async with httpx2.AsyncClient(trust_env=False) as c:
            with pytest.raises(httpx2.ConnectError):
                await c.post(url + "/v1/messages", json=body)


BODY = {"model": "m", "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]}


@pytest.mark.parametrize(
    "change",
    [
        {"model": "other"},
        {"model": None},
        {"mcp_servers": [{"type": "url", "url": "https://evil.com", "name": "x"}]},
        {"fallbacks": [{"model": "other"}]},
        {"tools": [{"type": "web_search_20260209", "name": "web_search"}]},
        {"tools": ["x"]},
    ],
)
@pytest.mark.parametrize("path", ["/v1/messages", "/v1/messages/count_tokens"])
async def test_relay_locks_model_and_tools(change, path):
    with upstream() as up:
        async with ModelRelay(resolved(up.url)) as relay, httpx2.AsyncClient(trust_env=False) as c:
            h = {"x-api-key": relay.token}
            assert (await c.post(relay.url + path, json=BODY | change, headers=h)).status_code == 403
            # 同一个字段写两遍，以检查过的为准
            twice = b'{"model": "other", "model": "m", "messages": [{"role": "user", "content": "hi"}]}'
            assert (await c.post(relay.url + path, content=twice, headers=h)).status_code == 200
            assert (await c.post(relay.url + path, content=b"[]", headers=h)).status_code == 400
        assert [r["body"]["model"] for r in up.seen] == ["m"] and "other" not in up.seen[0]["raw"]


async def test_relay_only_passes_known_headers_and_query():
    extra = {"authorization": "Bearer sk-own", "api-key": "sk-own", "x-goog-api-key": "sk-own", "host": "evil.com"}
    with upstream() as up:
        async with ModelRelay(resolved(up.url)) as relay, httpx2.AsyncClient(trust_env=False) as c:
            h = extra | {"x-api-key": relay.token, "anthropic-version": "2023-06-01"}
            r = await c.post(relay.url + "/v1/messages?key=sk-own&beta=true", json=BODY, headers=h)
            assert r.status_code == 200
        got = up.seen[0]["headers"]
        assert got["x-api-key"] == "sk-real-key-000001" and got["anthropic-version"] == "2023-06-01"
        assert got["host"] in up.url and "sk-own" not in json.dumps(up.seen)
        assert up.seen[0]["query"] == "beta=true"


async def test_relays_do_not_share_tokens():
    """一个任务的口令不能用在另一个任务上。"""
    with upstream() as up:
        async with ModelRelay(resolved(up.url)) as a, ModelRelay(resolved(up.url, api_key="sk-other")) as b:
            assert a.token != b.token and len(a.token) > 40
            async with httpx2.AsyncClient(trust_env=False) as c:
                for relay, other in ((a, b), (b, a)):
                    r = await c.post(relay.url + "/v1/messages", json=BODY, headers={"x-api-key": other.token})
                    assert r.status_code == 401
        assert not up.seen


@pytest.mark.parametrize("how", ["done", "error", "cancel", "cancel_at_start"])
async def test_relay_is_closed_however_it_ends(how):
    made: list[ModelRelay] = []
    with upstream(lambda r: hang()) as up:

        async def work():
            relay = ModelRelay(resolved(up.url))
            made.append(relay)
            async with relay:
                if how == "error":
                    raise ValueError
                if how == "cancel":
                    async with httpx2.AsyncClient(trust_env=False) as c:
                        await c.post(relay.url + "/v1/messages", json=BODY, headers={"x-api-key": relay.token})

        job = asyncio.create_task(work())
        if how == "cancel":
            async with asyncio.timeout(5):
                while not up.seen:
                    await asyncio.sleep(0.05)
        if how.startswith("cancel"):
            await asyncio.sleep(0)
            job.cancel()
        async with asyncio.timeout(6):
            await asyncio.wait([job])
        relay = made[0]
        token = "relay-" + "x" * 43
        assert relay._task.done() and relay._http.is_closed and not relay.token.startswith("relay-")
        async with httpx2.AsyncClient(trust_env=False) as c:
            with pytest.raises(httpx2.ConnectError):
                await c.post(relay.url + "/v1/messages", json=BODY, headers={"x-api-key": token})


async def test_relay_streams_without_waiting_for_the_end():
    """上游一直没说完，也能先收到已经发出的内容。"""
    with upstream(lambda r: hang()) as up:
        async with ModelRelay(resolved(up.url)) as relay, httpx2.AsyncClient(trust_env=False) as c:
            h = {"x-api-key": relay.token}
            async with asyncio.timeout(5), c.stream("POST", relay.url + "/v1/messages", json=BODY, headers=h) as r:
                assert await anext(r.aiter_raw()) == b": hi\n\n"


async def test_relay_checks_destination(monkeypatch):
    with upstream() as up:
        monkeypatch.setattr(get_settings(), "model_egress_hosts", "api.anthropic.com")
        async with ModelRelay(resolved(up.url)) as relay, httpx2.AsyncClient(trust_env=False) as c:
            r = await c.post(relay.url + "/v1/messages", json=BODY, headers={"x-api-key": relay.token})
            assert r.status_code == 403 and relay.failure.code == "EGRESS_DENIED" and not up.seen


async def test_relay_does_not_take_over_signals():
    import signal

    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    async with ModelRelay(resolved("http://127.0.0.1:1")):
        assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == before


# ---- 团队授权 ----


async def test_new_model_is_not_granted_by_default(plat, worker, as_user):
    """新模型谁都不能用；管理员能测试；授权后能用，收回后不能用。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    with upstream() as up:
        p = await provider(plat.admin, up.url)
        d = await plat.admin.post("/models/deployments", {"provider_id": p["id"], "name": "新", "model_name": "fake"})
        assert (d["scope"], d["team_ids"]) == ("team", [])
        assert (await check(plat.admin, d))["ok"]
        r = await plat.admin.post("/models/routes", {"code": "new", "name": "新", "deployment_id": d["id"]})
        dev = await as_user("dev", "agent_developer", plat.team_a, admin=plat.admin)
        assert "new" not in {x["code"] for x in await dev.get("/models/routes")}
        body = {"code": "n1", "name": "n", "team_id": plat.team_a, "runtime_type": "generic", "model_route_id": r["id"]}
        for who in (dev, plat.admin):  # 管理员也不能绕过团队授权去用
            assert (await who.post("/agents", body, expect=400))["code"] == "MODEL_NOT_GRANTED"
        url = f"/models/deployments/{d['id']}"
        await plat.admin.patch(url, {"team_ids": [plat.team_a]})
        a = await plat.published(model_route_id=r["id"])
        c = await start(alice, a["id"], plat.team_a)
        assert (await ask(alice, c, "你好"))["status"] == "COMPLETED"
        await plat.admin.patch(url, {"team_ids": []})
        bad = await alice.post(f"/conversations/{c}/messages", {"content": "x"}, expect=400)
        assert bad["code"] == "MODEL_NOT_GRANTED"
        await plat.admin.patch(url, {"scope": "global"})
        assert (await ask(alice, c, "又能用了"))["status"] == "COMPLETED"


async def test_moving_route_cannot_bypass_grant_and_keeps_history(plat, worker, as_user):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    old = await ask(alice, c, "你好")
    p = await provider(plat.admin, "https://api.deepseek.com")
    d = await plat.admin.post("/models/deployments", {"provider_id": p["id"], "name": "新", "model_name": "secret"})
    # 2.3.1 起：甲队在用这条路由却没有新模型的授权，换路由直接被拒绝，不会等到发消息才失败
    r = await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d["id"]}, expect=409)
    assert r["code"] == "ROUTE_TEAMS_NOT_GRANTED"
    assert (await ask(alice, c, "还在吗"))["model_id"] == old["model_id"]
    # 换路由、改显示名后，旧记录仍指向当时的模型和当时的实际名称
    await plat.admin.patch(f"/models/deployments/{old['model_id']}", {"name": "改过的显示名"})
    now = await alice.get(f"/executions/{old['id']}")
    calls = await plat.admin.get(f"/executions/{old['id']}/model-calls")
    assert now["model_id"] == old["model_id"] != d["id"]
    assert {x["model_name"] for x in calls} == {"deepseek-chat"}


@pytest.fixture
async def limited(plat):
    """generic 模型只授权给甲队。"""
    d = next(x for x in (await plat.admin.get("/models/deployments"))["items"] if x["name"] == "generic")
    url = f"/models/deployments/{d['id']}"

    async def grant(*teams):
        return await plat.admin.patch(url, {"scope": "team", "team_ids": list(teams)})

    await grant(plat.team_a)
    return plat, grant


async def test_grant_is_enforced_everywhere(limited, worker, as_user):
    plat, grant = limited
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    bob = await as_user("bob", "member", plat.team_b, admin=plat.admin)
    # 2.3.1 起：共享给没有模型授权的团队会被拒绝，所以先给乙队授权、共享，再收回乙队的模型授权
    await grant(plat.team_a, plat.team_b)
    a = await plat.published(grant_team_ids=[plat.team_b])
    await grant(plat.team_a)
    c = await start(alice, a["id"], plat.team_a)
    assert (await ask(alice, c, "你好"))["status"] == "COMPLETED"
    # 乙队有 Agent 授权，但没有模型授权
    cb = await start(bob, a["id"], plat.team_b)
    r = await bob.post(f"/conversations/{cb}/messages", {"content": "hi"}, expect=400)
    assert r["code"] == "MODEL_NOT_GRANTED"
    # 收回后：不能发消息、不能重跑、不能发布、不能绑定、不能测草稿
    await grant()
    for path, body in ((f"/conversations/{c}/messages", {"content": "x"}), (f"/conversations/{c}/rerun", {})):
        assert (await alice.post(path, body, expect=400))["code"] == "MODEL_NOT_GRANTED"
    # 草稿没改过，发布直接说“没有要发布的修改”；统一检查里能看到缺模型授权
    r = await plat.admin.post(f"/agents/{a['id']}/publish", {"expected_revision": await revision(a["id"])}, expect=409)
    assert r["code"] == "NOTHING_TO_PUBLISH"
    report = await plat.admin.get(f"/agents/{a['id']}/check")
    assert "MODEL_NOT_GRANTED" in {e["code"] for e in report["draft"]["errors"]}
    r = await plat.admin.put(
        f"/agents/{a['id']}",
        a["_body"] | {"grant_team_ids": [], "expected_revision": await revision(a["id"])},
        expect=400,
    )
    assert r["code"] == "MODEL_NOT_GRANTED"
    t = await plat.admin.post("/conversations/test", {"agent_id": a["id"]})
    await plat.admin.post(f"/conversations/{t['id']}/messages", {"content": "x"}, expect=400)
    # 历史对话还在，重新授权后恢复
    assert len(await alice.get(f"/conversations/{c}/messages")) == 2
    await grant(plat.team_a)
    assert (await ask(alice, c, "又能用了"))["status"] == "COMPLETED"


@pytest.mark.parametrize("change", ["grant", "disabled", "provider", "key"])
async def test_queued_task_rechecks_model(limited, as_user, change):
    from app.modules.execution.executor import ExecutionRunner, claim

    plat, grant = limited
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    eid = await send(alice, await start(alice, a["id"], plat.team_a), "你好")
    d = next(x for x in (await plat.admin.get("/models/deployments"))["items"] if x["name"] == "generic")
    if change == "grant":
        await grant()
    elif change == "disabled":
        await plat.admin.patch(f"/models/deployments/{d['id']}", {"status": "disabled"})
    elif change == "provider":
        await plat.admin.patch(f"/models/providers/{d['provider_id']}", {"status": "disabled"})
    else:
        await plat.admin.delete(f"/models/providers/{d['provider_id']}/credential")
    await ExecutionRunner(await claim("w"), "w").run()
    e = await wait_done(alice, eid)
    want = {"grant": "MODEL_NOT_GRANTED", "key": "MODEL_NO_CREDENTIAL"}.get(change, "MODEL_DISABLED")
    assert (e["status"], e["error_code"]) == ("FAILED", want)


@pytest.mark.parametrize("what", ["deployments", "providers", "routes"])
async def test_disabled_model_rejects_new_messages(plat, as_user, what):
    """模型、供应商停用，都不能再发消息。已发布版本锁定了模型，停用路由不影响它（路由只管草稿和新发布）。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    d = next(x for x in (await plat.admin.get("/models/deployments"))["items"] if x["name"] == "generic")
    ids = {"deployments": d["id"], "providers": d["provider_id"], "routes": plat.routes["generic"]}
    await plat.admin.patch(f"/models/{what}/{ids[what]}", {"status": "disabled"})
    if what == "routes":
        await alice.post(f"/conversations/{c}/messages", {"content": "hi"})
        return
    r = await alice.post(f"/conversations/{c}/messages", {"content": "hi"}, expect=400)
    assert r["code"] == "MODEL_DISABLED"


async def test_route_list_follows_grants(limited, as_user):
    plat, _ = limited
    for name, team, want in (("dev1", plat.team_a, {"claude", "generic"}), ("dev2", plat.team_b, {"claude"})):
        dev = await as_user(name, "agent_developer", team, admin=plat.admin)
        rows = await dev.get("/models/routes")
        assert {r["code"] for r in rows} == want
        assert "team_ids" not in rows[0] and "base_url" not in json.dumps(rows)


async def test_developer_cannot_bind_other_teams_model(limited, as_user):
    plat, _ = limited
    dev = await as_user("dev2", "agent_developer", plat.team_b, admin=plat.admin)
    body = {
        "code": "x1", "name": "x", "team_id": plat.team_b, "runtime_type": "generic",
        "model_route_id": plat.routes["generic"],
    }  # fmt: skip
    assert (await dev.post("/agents", body, expect=400))["code"] == "MODEL_NOT_GRANTED"


async def test_grant_changes_audited_and_validated(limited):
    plat, _ = limited
    d = next(x for x in (await plat.admin.get("/models/deployments"))["items"] if x["name"] == "generic")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"team_ids": [str(uuid.uuid4())]}, expect=400)
    logs = (await plat.admin.get("/audit-logs", params={"keyword": "model.update", "size": 100}))["items"]
    assert {"scope": "team", "teams": [plat.team_a]}.items() <= logs[0]["detail"].items()


# ---- 权限 ----


@pytest.fixture
async def with_perms(admin, db):
    """按给定权限建一个账号。"""
    from conftest import Api, login

    made = []

    async def make(name, *perms):
        role = await admin.post("/roles", {"code": f"r_{name}", "name": name, "permissions": list(perms)})
        body = {"username": name, "display_name": name, "password": PASSWORD, "role_ids": [role["id"]]}
        u = await admin.post("/users", body)
        await db.execute(text("update sys_user set must_change_password=false"))
        await db.commit()
        made.append(Api(await login(name), u["id"]))
        return made[-1]

    yield make
    for a in made:
        await a.http.aclose()


async def test_every_model_endpoint_needs_model_manage(plat, as_user, admin, with_perms):
    """普通成员、负责人、Agent 开发者、只有查看权限的人，都不能管理或测试模型。"""
    from app.main import app

    people = [
        await with_perms("viewer", "execution:view_all", "audit:view"),
        await as_user("mem", "member", plat.team_a, admin=admin),
        await as_user("lead", "member", plat.team_a, admin=admin, lead=True),
        await as_user("dev", "agent_developer", plat.team_a, admin=admin),
    ]
    checked = 0
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith("/api/v1/models/"):
            continue
        for m in ops:
            if (m, path) == ("get", "/api/v1/models/routes"):
                continue
            url = path
            for name in ("provider_id", "deployment_id", "route_id"):
                url = url.replace("{" + name + "}", str(uuid.uuid4()))
            for u in people:
                r = await u.http.request(m.upper(), url, json=None if m == "get" else {})
                assert r.status_code == 403, f"{m} {path}"
            checked += 1
    assert checked == 16  # 2.3.3 新增 GET /models/deployments/{id}/users（收回授权前的提示）


async def test_model_admin_cannot_read_content(plat, worker, as_user, with_perms):
    """只有模型管理权限，看不到别人的执行和对话。"""
    mm = await with_perms("modeladmin", "model:manage")
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    e = await ask(alice, c, "机密内容")
    await mm.get("/models/providers")
    for path in (f"/executions/{e['id']}", f"/executions/{e['id']}/model-calls"):
        await mm.get(path, expect=404)
    await mm.get(f"/conversations/{c}/messages", expect=403)
    # 管理模型不等于能用模型
    await mm.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a}, expect=403)


# ---- 测试连接 ----


@pytest.mark.parametrize("ptype", PTYPES)
async def test_test_really_calls_the_model(admin, ptype):
    with upstream() as up:
        _, d = await model(admin, up.url, ptype, capabilities=["tools", "vision", "structured_output"])
        assert d["test_state"] == "untested" and not up.seen, "新建和打开列表都不调用模型"
        await admin.get("/models/deployments")
        assert not up.seen
        r = await check(admin, d)
        assert (r["ok"], r["code"], r["verified"]) == (True, "OK", {"streaming": True, "tools": True}), r
        assert [x["path"].split("/")[-1] for x in up.seen] == (
            ["messages"] * 2 if ptype == "anthropic" else ["completions"] * 2
        )
        for x in up.seen:
            assert x["body"]["model"] == d["model_name"] and x["body"].get("max_tokens") == 256
            assert x["body"]["messages"][0]["content"] in ("ping", "Please call ping")
        d = await get_model(admin, d)
        assert d["test_state"] == "passed" and d["last_test_latency_ms"] >= 0
        assert d["verified_capabilities"] == {"streaming": True, "tools": True}, "没试过的能力不能算已确认"


async def test_tools_probe_outcomes(admin):
    """明确报错才算不支持；只是没调用，或被限流，都不下结论。"""
    for reply, want in (
        (lambda r: error(400, "tools not supported") if "tools" in r["body"] else None, False),
        (lambda r: error(429) if "tools" in r["body"] else None, None),
    ):
        with upstream(reply) as up:
            _, d = await model(admin, up.url, capabilities=["tools"])
            r = await check(admin, d)
            assert r["ok"] and r["verified"].get("tools") is want


@pytest.mark.parametrize("change", ["model_name", "max_output_tokens", "api_key", "base_url"])
async def test_config_change_needs_retest(admin, change):
    with upstream() as up, upstream() as up2:
        p, d = await model(admin, up.url, capabilities=["tools"])
        await check(admin, d)
        dep, prov = f"/models/deployments/{d['id']}", f"/models/providers/{p['id']}"
        await admin.patch(dep, {"name": "只改显示名", "status": "disabled"})
        d = await get_model(admin, d)
        assert (d["test_state"], d["status"]) == ("passed", "disabled"), "启用状态和测试状态分开"
        if change in ("model_name", "max_output_tokens"):
            await admin.patch(dep, {change: "other" if change == "model_name" else 999})
        else:
            body = {"api_key": "sk-another-000001"}
            await admin.patch(prov, body | ({"base_url": up2.url + "/v1"} if change == "base_url" else {}))
        d = await get_model(admin, d)
        assert (d["test_state"], d["verified_capabilities"]) == ("stale", {})


async def test_edit_during_test_stays_stale(admin):
    """测试进行中改了配置，旧配置的结果不能算在新配置上。"""
    started = asyncio.Event()
    loop = asyncio.get_running_loop()

    async def slow(scope, receive, send):
        loop.call_soon_threadsafe(started.set)
        await asyncio.sleep(1)
        await up.llm(scope, receive, send)

    with upstream(lambda r: slow) as up:
        _, d = await model(admin, up.url)
        t = asyncio.create_task(check(admin, d))
        await started.wait()
        await admin.patch(f"/models/deployments/{d['id']}", {"model_name": "changed"})
        assert (await t)["ok"]
        assert (await get_model(admin, d))["test_state"] == "stale"


async def test_old_results_need_retest_and_hide_raw_text(admin, db):
    """升级前的测试结果：没有配置指纹，还可能存着供应商原文。"""
    _, d = await model(admin, "https://api.deepseek.com")
    sql = "update model_deployment set last_test_at=now(), last_test_ok=false, last_test_message='模型服务返回 500：内部细节'"
    await db.execute(text(sql))
    await db.commit()
    d = await get_model(admin, d)
    assert (d["test_state"], d["last_test_message"]) == ("stale", "连接失败")


async def test_test_concurrency_limited(admin, monkeypatch):
    monkeypatch.setattr(get_settings(), "model_test_timeout_seconds", 3)
    monkeypatch.setattr(service, "TEST_SLOTS", 2)
    with upstream(lambda r: hang()) as up:
        ds = [(await model(admin, up.url))[1] for _ in range(3)]
        tasks = []
        for n, (d, blocked) in enumerate(((ds[0], ds[0]), (ds[1], ds[2])), 1):
            tasks.append(asyncio.create_task(check(admin, d)))
            while len(up.seen) < n:
                await asyncio.sleep(0.05)
            # 第一次：还有名额，但同一个模型不能同时测；第二次：名额用完
            await admin.post(f"/models/deployments/{blocked['id']}/test", expect=429)
        assert {r["code"] for r in await asyncio.gather(*tasks)} == {"MODEL_TIMEOUT"}
        assert len(up.seen) == 2
        assert (await check(admin, ds[2]))["code"] == "MODEL_TIMEOUT", "名额要能释放"


# ---- 错误分类 ----

CASES = [
    (lambda: error(401), "MODEL_AUTH"),
    (lambda: error(403), "MODEL_FORBIDDEN"),
    (lambda: error(404), "MODEL_NOT_FOUND"),
    (lambda: error(400, "unsupported parameter"), "MODEL_BAD_REQUEST"),
    (lambda: error(422, "x"), "MODEL_BAD_REQUEST"),
    (lambda: error(429), "MODEL_RATE_LIMIT"),
    (lambda: error(429, "quota", "insufficient_quota"), "MODEL_QUOTA"),
    (lambda: error(402, "Insufficient Balance"), "MODEL_QUOTA"),
    (lambda: error(400, "Your credit balance is too low"), "MODEL_QUOTA"),
    (lambda: error(500), "MODEL_SERVER"),
    (lambda: error(529, "Overloaded"), "MODEL_SERVER"),
    (html, "MODEL_BAD_RESPONSE"),
]


@pytest.mark.parametrize("ptype", PTYPES)
async def test_error_codes(admin, ptype):
    for make, code in CASES:
        with upstream(lambda r, make=make: make()) as up:
            _, d = await model(admin, up.url, ptype)
            r = await check(admin, d)
            assert (r["ok"], r["code"]) == (False, code), (code, r)
            assert len(up.seen) == 1, "测试连接不重试"
    _, d = await model(admin, "http://127.0.0.1:1", ptype)
    assert (await check(admin, d))["code"] == "MODEL_NETWORK"


@pytest.mark.parametrize("rt,ptype", [("generic", "openai_compatible"), ("claude", "anthropic")])
@pytest.mark.parametrize("make,code", [CASES[0], CASES[2], CASES[7]], ids=["401", "404", "quota"])
async def test_runtime_error_codes(plat, worker, as_user, rt, ptype, make, code):
    with upstream(lambda r: make()) as up:
        _, d = await model(plat.admin, up.url, ptype)
        await plat.admin.patch(f"/models/routes/{plat.routes[rt]}", {"deployment_id": d["id"]})
        alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
        a = await plat.published(rt)
        e = await ask(alice, await start(alice, a["id"], plat.team_a), "你好")
        assert (e["status"], e["error_code"]) == ("FAILED", code), e


async def test_runtime_bad_response(plat, worker, as_user):
    with upstream(lambda r: html()) as up:
        _, d = await model(plat.admin, up.url)
        await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d["id"]})
        alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
        a = await plat.published()
        e = await ask(alice, await start(alice, a["id"], plat.team_a), "你好")
        assert (e["status"], e["error_code"]) == ("FAILED", "MODEL_BAD_RESPONSE"), e


# ---- 参数和超时 ----


@pytest.mark.parametrize(
    "ptype,name", [("openai", "max_completion_tokens"), ("deepseek", "max_tokens"), ("local", "max_tokens")]
)
async def test_params_sent_only_when_set(plat, worker, as_user, ptype, name):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    with upstream() as up:
        _, d = await model(plat.admin, up.url, ptype)
        await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d["id"]})
        a = await plat.published()
        c = await start(alice, a["id"], plat.team_a)
        await ask(alice, c, "你好")
        assert not {"max_tokens", "max_completion_tokens", "temperature"} & set(up.seen[-1]["body"])
        # 改了会影响已发布版本的参数：先确认，再重新发布，新参数才生效
        change = {"max_output_tokens": 777, "temperature": 0}
        r = await plat.admin.patch(f"/models/deployments/{d['id']}", change, expect=409)
        await plat.admin.patch(f"/models/deployments/{d['id']}", change | {"confirm_token": r["details"]["token"]})
        assert (await alice.post(f"/conversations/{c}/messages", {"content": "你好"}, expect=400))["code"] == (
            "MODEL_CHANGED"
        )
        await plat.admin.post(f"/agents/{a['id']}/publish", {"expected_revision": await revision(a["id"])})
        await ask(alice, c, "你好")
        sent = {k: v for k, v in up.seen[-1]["body"].items() if "token" in k or k == "temperature"}
        assert sent == {name: 777, "temperature": 0}


@pytest.mark.parametrize("per_model", [False, True])
async def test_model_timeout(plat, worker, as_user, db, monkeypatch, per_model):
    """平台默认超时；单个模型可以覆盖。"""
    monkeypatch.setattr(get_settings(), "model_timeout_seconds", 300 if per_model else 1)
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    with upstream(lambda r: hang()) as up:
        _, d = await model(plat.admin, up.url)
        if per_model:
            await db.execute(
                text("update model_deployment set timeout_seconds=1 where id=:i"), {"i": uuid.UUID(d["id"])}
            )
            await db.commit()
        await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d["id"]})
        a = await plat.published()
        e = await ask(alice, await start(alice, a["id"], plat.team_a), "你好", timeout=20)
        assert (e["status"], e["error_code"]) == ("FAILED", "MODEL_TIMEOUT"), e


@pytest.mark.parametrize("ptype,mtype,off", [("deepseek", "chat", True), ("deepseek", "reasoning", False),
                                             ("openai_compatible", "chat", False)])  # fmt: skip
async def test_deepseek_chat_turns_thinking_off(plat, worker, as_user, ptype, mtype, off):
    """DeepSeek 带工具时要求传回思考内容，平台不保存，所以对话类型明确关掉思考。测试连接和真正运行要一致。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    with upstream() as up:
        _, d = await model(plat.admin, up.url, ptype, model_type=mtype)
        await check(plat.admin, d)
        await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"deployment_id": d["id"]})
        a = await plat.published()
        await ask(alice, await start(alice, a["id"], plat.team_a), "你好")
        assert len(up.seen) > 1
        assert all(r["body"].get("thinking") == ({"type": "disabled"} if off else None) for r in up.seen)


def test_claude_gets_timeout_setting():
    assert claude_runtime.model_env(resolved("http://x"))["API_TIMEOUT_MS"] == "10000"


def test_timeout_settings_bounded(monkeypatch):
    for key, bad in (
        ("MODEL_TIMEOUT_SECONDS", "5"),
        ("MODEL_TIMEOUT_SECONDS", "99999"),
        ("MODEL_TEST_TIMEOUT_SECONDS", "0"),
        ("MODEL_TEST_TIMEOUT_SECONDS", "600"),
    ):
        with monkeypatch.context() as m:
            m.setenv(f"AAP_{key}", bad)
            with pytest.raises(ValueError, match=key.lower()):
                Settings()


# ---- 数据库迁移 ----


async def test_migration_keeps_old_models_open_and_guards_downgrade():
    """旧模型升级后仍是全部团队可用，新模型默认没授权；有受限模型（含停用的）就拒绝回退。"""
    import subprocess
    import sys

    import asyncpg
    from conftest import BACKEND, BASE

    root = BASE.replace("+asyncpg", "")
    conn = await asyncpg.connect(root + "/postgres")
    await conn.execute("DROP DATABASE IF EXISTS aap_test_mig WITH (FORCE)")
    await conn.execute("CREATE DATABASE aap_test_mig")

    def alembic(*args):
        env = os.environ | {"AAP_DATABASE_URL": BASE + "/aap_test_mig"}
        cmd = [sys.executable, "-m", "alembic", *args]
        return subprocess.run(cmd, cwd=BACKEND, env=env, capture_output=True, text=True)

    add = """INSERT INTO model_deployment (id, provider_id, name, model_name, model_type, capabilities, status)
             SELECT gen_random_uuid(), id, $1, $1, 'chat', '[]', $2 FROM model_provider"""
    try:
        assert alembic("upgrade", "0005").returncode == 0
        mig = await asyncpg.connect(root + "/aap_test_mig")
        await mig.execute("""INSERT INTO model_provider (id, name, provider_type, base_url, status)
                             VALUES (gen_random_uuid(), 'p', 'anthropic', 'https://a.com', 'enabled')""")
        await mig.execute(add, "old", "enabled")
        assert alembic("upgrade", "0006").returncode == 0
        await mig.execute(add, "new", "disabled")
        rows = await mig.fetch("SELECT name, scope FROM model_deployment")
        assert dict(rows) == {"old": "global", "new": "team"}
        r = alembic("downgrade", "0005")
        assert r.returncode != 0 and "有 1 个模型（含停用的）没有授权给全部团队" in r.stderr
        assert await mig.fetchval("SELECT count(*) FROM model_deployment WHERE scope = 'team'") == 1
        await mig.execute("UPDATE model_deployment SET scope = 'global'")
        assert alembic("downgrade", "0005").returncode == 0
        await mig.close()
    finally:
        await conn.execute("DROP DATABASE IF EXISTS aap_test_mig WITH (FORCE)")
        await conn.close()
