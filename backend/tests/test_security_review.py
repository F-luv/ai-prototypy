"""2.1 最终安全复核。每条都是实际走通过的攻击路径，数据库用真实的 PostgreSQL。"""

import asyncio
import io
import json
import logging
import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import pytest
from conftest import BASE, PASSWORD, Api, login, make_user, new_http
from platform_kit import ask, send, start
from sqlalchemy import text

from app.core import security
from app.core.config import get_settings
from app.core.logging import JsonFormatter
from app.db.session import get_sessionmaker
from app.modules.audit import service as audit

NEW = "Another-pass-1"


@pytest.fixture
async def custom(admin, db):
    made = []

    async def make(name, *perms):
        role = await admin.post("/roles", {"code": f"r_{name}", "name": name, "permissions": list(perms)})
        body = {"username": name, "display_name": name, "password": PASSWORD, "role_ids": [role["id"]]}
        u = await admin.post("/users", body)
        sql = "update sys_user set must_change_password=false, password_set_by=null where username=:u"
        await db.execute(text(sql), {"u": name})
        await db.commit()
        api = Api(await login(name), u["id"])
        api.role = role["id"]
        made.append(api)
        return api

    yield make
    for a in made:
        await a.http.aclose()


async def role_id(admin, code):
    return next(r["id"] for r in await admin.get("/roles") if r["code"] == code)


async def try_login(username, password, ip=None):
    async with new_http() as h:
        headers = {"X-Real-IP": ip} if ip else {}
        body = {"username": username, "password": password}
        return (await h.post("/api/v1/auth/login", json=body, headers=headers)).status_code


# ---- 密码重置与账号接管 ----


async def test_cannot_reset_higher_privilege_accounts(custom):
    hr = await custom("hr1", "user:manage", "agent:use")
    boss, auditor = await make_user("boss", "platform_admin"), await custom("aud1", "audit:view")
    for target in (boss, auditor.user_id):
        await hr.post(f"/users/{target}/reset-password", {"new_password": NEW}, expect=403)


async def test_remove_from_team_then_reset_is_blocked(plat, worker, as_user, custom):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    m = await custom("both1", "user:manage", "team:manage", "agent:use")
    await m.delete(f"/teams/{plat.team_a}/members/{alice.user_id}")
    await m.post(f"/users/{alice.user_id}/reset-password", {"new_password": NEW}, expect=403)
    await plat.admin.post(f"/users/{alice.user_id}/reset-password", {"new_password": NEW})


@pytest.mark.parametrize("via", ["user", "role"])
async def test_temp_password_setter_cannot_ride_promotion(admin, custom, via):
    """人事知道初始密码。对方改密码之前，谁也不能给这个账号加人事没有的权限。"""
    hr = await custom("hr1", "user:manage", "agent:use")
    plain = await admin.post("/roles", {"code": "plain_role", "name": "p", "permissions": ["agent:use"]})
    u = await hr.post(
        "/users", {"username": "newbie", "display_name": "n", "password": PASSWORD, "role_ids": [plain["id"]]}
    )
    if via == "user":
        call = admin.patch, f"/users/{u['id']}", {"role_ids": [await role_id(admin, "platform_admin")]}
    else:
        call = admin.put, f"/roles/{plain['id']}", {"name": "p", "permissions": ["agent:use", "audit:view"]}
    fn, path, body = call
    assert (await fn(path, body, expect=400))["code"] == "PASSWORD_CHANGE_PENDING"
    async with new_http() as h:
        await h.post("/api/v1/auth/login", json={"username": "newbie", "password": PASSWORD})
        await h.post("/api/v1/auth/change-password", json={"old_password": PASSWORD, "new_password": NEW})
    await fn(path, body)


async def test_reset_by_lower_privilege_also_blocks_promotion(admin, custom):
    """账号是管理员建的，但人事重置过密码：人事知道现在的密码，所以同样不能升权。"""
    hr = await custom("hr1", "user:manage", "agent:use")
    u = await admin.post("/users", {"username": "ops", "display_name": "o", "password": PASSWORD})
    await hr.post(f"/users/{u['id']}/reset-password", {"new_password": NEW})
    await admin.patch(f"/users/{u['id']}", {"role_ids": [await role_id(admin, "platform_admin")]}, expect=400)


async def test_admin_can_still_set_up_accounts_before_first_login(admin):
    """管理员自己建的账号不受影响：他本来就有这些权限。"""
    u = await admin.post("/users", {"username": "ops", "display_name": "o", "password": PASSWORD})
    await admin.patch(f"/users/{u['id']}", {"role_ids": [await role_id(admin, "platform_admin")]})


async def test_protected_fields_cannot_be_set(admin, as_user):
    u = await as_user("alice")
    for field in ("must_change_password", "password_hash", "ever_in_team", "password_set_by", "username"):
        await admin.patch(f"/users/{u.user_id}", {field: "x"}, expect=422)
        await u.patch(f"/users/{u.user_id}", {field: "x"}, expect=403)


async def test_change_password_cannot_overwrite_admin_reset(admin, as_user, monkeypatch):
    alice, real = await as_user("alice"), security.hash_password

    async def slow(p):
        if p == "Attacker-pass1":
            await asyncio.sleep(1.2)
        return await real(p)

    monkeypatch.setattr(security, "hash_password", slow)
    body = {"old_password": PASSWORD, "new_password": "Attacker-pass1"}
    t = asyncio.create_task(alice.post("/auth/change-password", body))
    await asyncio.sleep(0.4)
    await admin.post(f"/users/{alice.user_id}/reset-password", {"new_password": NEW})
    await t
    assert await try_login("alice", "Attacker-pass1") == 401
    assert await try_login("alice", NEW) == 200


# ---- 会话 ----


async def test_login_racing_with_reset_is_invalid(admin, as_user, monkeypatch):
    alice, real, gate = await as_user("alice"), security.create_session, asyncio.Event()

    async def slow(*a):
        await gate.wait()
        return await real(*a)

    monkeypatch.setattr(security, "create_session", slow)
    async with new_http() as h:
        t = asyncio.create_task(h.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD}))
        await asyncio.sleep(0.6)
        await admin.post(f"/users/{alice.user_id}/reset-password", {"new_password": NEW})
        gate.set()
        await t
        assert (await h.get("/api/v1/auth/me")).status_code == 401


async def test_session_uses_the_password_that_was_verified(admin, as_user, monkeypatch):
    """旧密码刚验证完、还没建会话时密码被重置：这次登录不能拿到新密码的会话。"""
    alice, real, gate, reached = await as_user("alice"), security.verify_password, asyncio.Event(), asyncio.Event()

    async def verify_then_wait(*a):
        ok = await real(*a)
        reached.set()
        await gate.wait()
        return ok

    monkeypatch.setattr(security, "verify_password", verify_then_wait)
    async with new_http() as h:
        t = asyncio.create_task(h.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD}))
        await reached.wait()
        await admin.post(f"/users/{alice.user_id}/reset-password", {"new_password": NEW})
        gate.set()
        await t
        assert (await h.get("/api/v1/auth/me")).status_code == 401


@pytest.mark.parametrize("how", ["reset", "change"])
async def test_sessions_die_even_if_redis_cleanup_fails(admin, as_user, monkeypatch, how):
    u = await as_user("alice")

    async def down(*_):
        raise ConnectionError

    monkeypatch.setattr(security, "destroy_all_sessions", down)
    with pytest.raises(ConnectionError):
        if how == "reset":
            await admin.post(f"/users/{u.user_id}/reset-password", {"new_password": NEW})
        else:
            await u.post("/auth/change-password", {"old_password": PASSWORD, "new_password": NEW})
    await u.get("/auth/me", expect=401)


async def test_old_format_session_requires_login(as_user):
    from app.db.redis import get_redis

    u = await as_user("alice")
    await get_redis().set(security._key(u.http.cookies["aap_session"]), u.user_id)
    await u.get("/auth/me", expect=401)


@pytest.mark.parametrize("change", ["disable_user", "leave_team", "disable_team", "logout", "reset"])
async def test_open_stream_stops_after_losing_access(plat, worker, as_user, change):
    from app.api.deps import current_context
    from app.core.errors import AppError
    from app.modules.execution import service

    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    e = uuid.UUID(await send(alice, await start(alice, a["id"], plat.team_a), "slow"))
    req = SimpleNamespace(
        method="GET",
        headers={},
        cookies=dict(alice.http.cookies),
        client=None,
        url=SimpleNamespace(path="/api/v1/executions"),
        state=SimpleNamespace(),
    )

    async def allowed():
        try:
            async with get_sessionmaker()() as s:
                await service.get_own(s, await current_context(req, s), e)
        except AppError:
            return False
        return True

    g = service.sse(e, "0", allowed)
    async with asyncio.timeout(30):
        async for x in g:
            if "text_delta" in x:
                break
        adm = plat.admin
        if change == "disable_user":
            await adm.patch(f"/users/{alice.user_id}", {"status": "disabled"})
        elif change == "leave_team":
            await adm.delete(f"/teams/{plat.team_a}/members/{alice.user_id}")
        elif change == "disable_team":
            await adm.patch(f"/teams/{plat.team_a}", {"status": "disabled"})
        elif change == "logout":
            await alice.post("/auth/logout")
        else:
            await adm.post(f"/users/{alice.user_id}/reset-password", {"new_password": NEW})
        loop = asyncio.get_running_loop()
        began, tail = loop.time(), [x async for x in g]
    assert loop.time() - began < 8 and not any("event: done" in x for x in tail)
    await adm.post(f"/executions/{e}/cancel")


async def test_stream_endpoint_wires_the_recheck(plat, worker, as_user, monkeypatch):
    from app.modules.execution import service

    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    eid = (await ask(alice, await start(alice, a["id"], plat.team_a), "x"))["id"]
    seen = []

    async def fake(_id, _last, still_allowed):
        seen.append(await still_allowed())
        await plat.admin.delete(f"/teams/{plat.team_a}/members/{alice.user_id}")
        seen.append(await still_allowed())
        yield ": x\n\n"

    monkeypatch.setattr(service, "sse", fake)
    await alice.http.get(f"/api/v1/executions/{eid}/stream")
    assert seen == [True, False]


# ---- 管理员保护 ----


async def _only_admin_via(admin, db, role):
    await db.execute(text("delete from sys_user_role"))
    sql = "insert into sys_user_role(id,user_id,role_id) values (gen_random_uuid(),:u,:r)"
    await db.execute(text(sql), {"u": admin.user_id, "r": role})
    await db.commit()


@pytest.mark.parametrize("left", [["system:admin"], ["system:admin", "user:manage"], ["user:manage", "role:manage"]])
async def test_last_admin_must_stay_effective(admin, db, left):
    full = ["system:admin", "user:manage", "role:manage"]
    role = await admin.post("/roles", {"code": "boss_role", "name": "b", "permissions": full})
    await _only_admin_via(admin, db, role["id"])
    await admin.put(f"/roles/{role['id']}", {"name": "b", "permissions": left}, expect=400)
    assert "role:manage" in (await admin.get("/auth/me"))["permissions"]


@pytest.mark.parametrize("other", ["disable", "strip_roles"])
async def test_cross_entry_race_keeps_an_admin(admin, as_user, db, monkeypatch, other):
    """两个不同入口同时动手：一个停用甲，一个改乙用的角色。把检查拖慢，让它们一定重叠。"""
    from app.modules.identity import public

    full = (await admin.get("/auth/me"))["permissions"]
    role = await admin.post("/roles", {"code": "boss_role", "name": "b", "permissions": full})
    b = await as_user("boss", "member")
    await admin.patch(f"/users/{b.user_id}", {"role_ids": [role["id"]]})
    real = public.count_active

    async def slow(*a):
        n = await real(*a)
        await asyncio.sleep(0.6)
        return n

    monkeypatch.setattr(public, "count_active", slow)
    body = {"status": "disabled"} if other == "disable" else {"role_ids": []}
    rs = await asyncio.gather(
        b.http.patch(f"/api/v1/users/{admin.user_id}", json=body),
        admin.http.put(f"/api/v1/roles/{role['id']}", json={"name": "b", "permissions": ["agent:use"]}),
    )
    assert sorted(r.status_code for r in rs) == [200, 400], [r.text for r in rs]


async def test_role_and_user_updates_do_not_deadlock(admin):
    ids = [
        (await admin.post("/roles", {"code": f"role_{i}", "name": "r", "permissions": ["agent:use"]}))["id"]
        for i in range(2)
    ]
    users = [await make_user(f"user{i}", "member") for i in range(3)]
    for u in users:
        await admin.patch(f"/users/{u}", {"role_ids": ids})
    jobs = []
    for i in range(12):
        perms = ["agent:use", "audit:view"] if i % 2 else ["agent:use"]
        jobs.append(admin.http.put(f"/api/v1/roles/{ids[i % 2]}", json={"name": "r", "permissions": perms}))
        jobs.append(admin.http.patch(f"/api/v1/users/{users[i % 3]}", json={"role_ids": ids[:: 1 if i % 2 else -1]}))
        jobs.append(
            admin.http.patch(f"/api/v1/users/{users[i % 3]}", json={"status": "active" if i % 2 else "disabled"})
        )
    assert {r.status_code for r in await asyncio.gather(*jobs)} == {200}


async def test_builtin_roles_protected(custom, admin):
    m = await custom("mgr1", "role:manage", "user:manage", "agent:use")
    for code in ("platform_admin", "member"):
        rid = await role_id(admin, code)
        await m.put(f"/roles/{rid}", {"name": "x", "permissions": []}, expect=400)
        await m.delete(f"/roles/{rid}", expect=400)
    more = ["role:manage", "user:manage", "agent:use", "system:admin"]
    await m.put(f"/roles/{m.role}", {"name": "x", "permissions": more}, expect=403)
    await m.patch(f"/users/{m.user_id}", {"role_ids": []}, expect=400)
    dev = await role_id(admin, "agent_developer")
    body = {"username": "puppet", "display_name": "p", "password": PASSWORD, "role_ids": [dev]}
    await m.post("/users", body, expect=403)


# ---- 登录限流 ----


@pytest.fixture
def proxy(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy", True)
    monkeypatch.setattr(get_settings(), "login_account_max_failures", 10)
    monkeypatch.setattr(get_settings(), "login_source_max_accounts", 8)


async def test_distributed_guessing_blocked_but_known_source_still_works(proxy):
    await make_user("victim", "member")
    assert await try_login("victim", PASSWORD, "10.0.0.1") == 200
    got = [await try_login("victim", f"bad{i}", f"10.9.0.{i}") for i in range(20)]
    assert got.count(429) == 10
    assert await try_login("victim", PASSWORD, "10.8.8.8") == 429, "陌生来源被拦"
    assert await try_login("victim", PASSWORD, "10.0.0.1") == 200, "本人常用的来源不受影响"


async def test_spraying_blocked_but_known_accounts_still_work(proxy):
    await make_user("regular", "member")
    assert await try_login("regular", PASSWORD, "10.0.0.1") == 200
    got = [await try_login(f"user{i}", "Company2026!", "10.0.0.1") for i in range(20)]
    assert got.count(429) == 12
    assert await try_login("regular", PASSWORD, "10.0.0.1") == 200, "同一出口的老用户不受影响"
    assert await try_login("user99", "x", "10.0.0.2") == 401, "别的来源不受影响"


async def test_name_variants_share_one_counter():
    names = ["root", "ROOT", " root", "root ", "rOOt", "Root\t"]
    assert [await try_login(n, "bad") for n in names] == [401] * 5 + [429]


async def test_forged_ip_headers_ignored_without_trusted_proxy():
    got = [await try_login("ghost", "bad", f"1.1.1.{i}") for i in range(7)]
    assert got == [401] * 5 + [429] * 2


async def test_control_characters_rejected():
    assert await try_login("a\x00b", "bad") == 422


async def test_counters_always_expire_and_success_leaves_no_debt(proxy):
    from app.db.redis import get_redis

    await make_user("victim", "member")
    for i in range(3):
        await try_login("victim", "bad", f"10.1.0.{i}")
    await try_login("victim", PASSWORD, "10.2.0.1")
    r = get_redis()
    for k in [k async for k in r.scan_iter("login:*")]:
        assert await r.ttl(k) > 0, k
        if k.startswith("login:account"):
            assert int(await r.get(k)) == 3


async def test_block_audited_once(proxy, admin):
    for i in range(30):
        await try_login("victim", "bad", f"10.3.0.{i}")
    logs = await admin.get("/audit-logs", params={"keyword": "login_locked"})
    assert [x["detail"]["reason"] for x in logs["items"]] == ["account"]


async def test_redis_down_fails_closed_with_503(as_user, monkeypatch):
    import httpx2
    import redis.exceptions as rx

    from app.api import deps
    from app.main import app

    u = await as_user("alice")
    cookie = {"Cookie": f"aap_session={u.http.cookies['aap_session']}"}

    async def down(*_):
        raise rx.ConnectionError("Error connecting to redis:6379")

    monkeypatch.setattr(deps, "resolve_session", down)
    t = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(transport=t, base_url="http://test", headers=cookie) as h:
        r = await h.get("/api/v1/auth/me")
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_UNAVAILABLE" and "6379" not in r.text


# ---- 敏感数据 ----


async def test_logs_hide_credentials():
    buf, root = io.StringIO(), logging.getLogger()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    try:
        for cols in ("id,username,password_hash", "id,nope,password_hash"):
            try:
                async with get_sessionmaker()() as s:
                    sql = f"insert into sys_user({cols}) values (gen_random_uuid(), :u, :p)"
                    await s.execute(text(sql), {"u": "z", "p": "$argon2id$v=19$SECRETHASH"})
            except Exception:
                root.exception("unhandled error")
        root.error(
            "%s", {"Authorization": "Basic dXNlcjpw", "cookie": "aap_session=SESSIONVALUE", "x-api-key": "plainkey1"}
        )
        root.error("cipher gAAAAABnSECRETCIPHERTEXT0123456789 end")
    finally:
        root.removeHandler(handler)
    out = buf.getvalue()
    for bad in ("SECRETHASH", "dXNlcjpw", "SESSIONVALUE", "plainkey1", "SECRETCIPHER"):
        assert bad not in out


async def test_audit_masks_every_credential_shape(db):
    audit.record(
        db, None, "x", "y",
        headers={"Authorization": "Bearer AAA111222", "Cookie": "BBB222"},
        items=[[{"access_token": "CCC333", "apiKey": "DDD444", "X-Api-Key": "EEE555", "client_secret": "FFF666"}]],
        note="key sk-ant-GGGGGGGGGG", name="正常内容",
    )  # fmt: skip
    await db.commit()
    detail = await db.scalar(text("select detail::text from audit_log where action='x'"))
    assert not [v for v in ("AAA1", "BBB2", "CCC3", "DDD4", "EEE5", "FFF6", "GGGG") if v in detail]
    assert "正常内容" in detail


async def test_denied_audit_survives_business_rollback(plat, as_user, monkeypatch):
    """业务事务里先写了数据再被拒绝：业务回滚，审计还在。"""
    from app.core.errors import Forbidden
    from app.modules.organization import service

    async def write_then_deny(db, ctx, data):
        audit.record(db, ctx, "should.rollback", "x")
        await db.flush()
        raise Forbidden("拒绝")

    monkeypatch.setattr(service, "update_org", write_then_deny)
    await plat.admin.put("/organization", {"name": "x"}, expect=403)
    got = [x["action"] for x in (await plat.admin.get("/audit-logs", params={"size": 100}))["items"]]
    assert "access.denied" in got and "should.rollback" not in got


async def test_admin_cannot_read_body_from_executions_or_audit(plat, worker, as_user):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    a = await plat.published()
    e = await ask(alice, await start(alice, a["id"], plat.team_a), "绝密正文")
    seen = [await plat.admin.get(f"/executions/{e['id']}{s}") for s in ("", "/events", "/tool-calls", "/model-calls")]
    seen += [await plat.admin.get(p, params={"size": 100}) for p in ("/audit-logs", "/executions")]
    assert "绝密正文" not in json.dumps(seen, ensure_ascii=False)


# ---- 数据库 ----


async def test_concurrent_account_creation(admin, db):
    names = ["dupe", "DUPE", "Dupe", "dUpE"] * 3
    body = [{"username": n, "display_name": "x", "password": PASSWORD} for n in names]
    rs = await asyncio.gather(*(admin.http.post("/api/v1/users", json=b) for b in body))
    assert sorted(r.status_code for r in rs) == [200] + [409] * 11
    assert await db.scalar(text("select count(*) from sys_user where lower(username)='dupe'")) == 1


async def test_migrations_with_existing_data():
    """从 0003 的真实旧数据升级：冲突时明确失败、不动数据；没冲突时正确回填。"""
    raw, name = BASE.replace("+asyncpg", ""), "aap_test_mig"
    root = await asyncpg.connect(raw + "/postgres")
    await root.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    await root.execute(f"CREATE DATABASE {name}")
    env = os.environ | {"AAP_DATABASE_URL": f"{BASE}/{name}"}

    def alembic(*args):
        cmd = [sys.executable, "-m", "alembic", *args]
        p = subprocess.run(cmd, cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True)
        return p.returncode, p.stderr

    assert alembic("upgrade", "0003")[0] == 0
    c = await asyncpg.connect(f"{raw}/{name}")
    ids = {k: uuid.uuid4() for k in ("admin", "hr", "teamed", "left", "Dup", "dup", "fresh")}
    for k, i in ids.items():
        sql = """insert into sys_user(id,username,display_name,password_hash,status,must_change_password,created_by)
                 values ($1,$2,'x','x','active',$3,$4)"""
        await c.execute(sql, i, k, k in ("fresh", "left"), ids["admin"])
    org, team = uuid.uuid4(), uuid.uuid4()
    await c.execute("insert into sys_organization(id,name,code,description) values ($1,'o','o','')", org)
    sql = "insert into sys_team(id,organization_id,name,code,description,status) values ($1,$2,'t','t','','active')"
    await c.execute(sql, team, org)
    sql = "insert into sys_team_member(id,team_id,user_id,member_role) values (gen_random_uuid(),$1,$2,'member')"
    await c.execute(sql, team, ids["teamed"])
    log = """insert into audit_log(id,user_id,action,resource_type,resource_id,outcome,detail)
             values (gen_random_uuid(),$1,$2,'x',$3,'success',$4)"""
    await c.execute(log, ids["admin"], "team.put_member", str(team), json.dumps({"user": str(ids["left"])}))
    await c.execute(log, ids["hr"], "user.reset_password", str(ids["left"]), "{}")

    code, err = alembic("upgrade", "head")
    assert code != 0 and "dup" in err and "请先改名" in err
    assert await c.fetchval("select version_num from alembic_version") == "0003"
    assert await c.fetchval("select count(*) from sys_user") == len(ids)
    await c.execute("update sys_user set username='dup2' where id=$1", ids["dup"])
    await c.execute("insert into sys_organization(id,name,code,description) values (gen_random_uuid(),'p','p','')")
    code, err = alembic("upgrade", "head")
    assert code != 0 and "只能有一个" in err
    assert await c.fetchval("select count(*) from sys_organization") == 2
    await c.execute("delete from sys_organization where code='p'")
    assert alembic("upgrade", "head")[0] == 0

    rows = {r["username"]: r for r in await c.fetch("select username, ever_in_team, password_set_by from sys_user")}
    assert {k for k, r in rows.items() if r["ever_in_team"]} == {"teamed", "left"}
    assert rows["fresh"]["password_set_by"] == ids["admin"], "没重置过，取创建人"
    assert rows["left"]["password_set_by"] == ids["hr"], "重置过，取重置的人"
    assert rows["teamed"]["password_set_by"] is None
    await c.close()
    await root.execute(f"DROP DATABASE {name} WITH (FORCE)")
    await root.close()
