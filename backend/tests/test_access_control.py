"""2.1 权限边界。每个用例都真的走一遍越权路径。"""

import ast
import asyncio
from pathlib import Path

import pytest
from conftest import PASSWORD, Api, login, make_user, new_http
from platform_kit import ask, send, start
from sqlalchemy import text

from app.modules.audit import service as audit

ZERO = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
async def custom(admin, db):
    """按给定权限建一个账号。"""
    made = []

    async def make(name, *perms):
        role = await admin.post("/roles", {"code": f"r_{name}", "name": name, "permissions": list(perms)})
        body = {"username": name, "display_name": name, "password": PASSWORD, "role_ids": [role["id"]]}
        u = await admin.post("/users", body)
        await db.execute(text("update sys_user set must_change_password=false"))
        await db.commit()
        api = Api(await login(name), u["id"])
        made.append(api)
        return api

    yield make
    for a in made:
        await a.http.aclose()


async def team(admin, code):
    return (await admin.post("/teams", {"name": code, "code": code}))["id"]


# ---- 每个接口 × 每种身份 ----
# 列：未登录 无角色 普通成员 负责人 团队管理 用户管理 审计员 平台管理员
WHO = ["anon", "none", "member", "lead", "teammgr", "hr", "auditor", "admin"]
ALL = [401] + [200] * 7
MATRIX = {
    ("GET", "/auth/me"): ALL,
    ("GET", "/organization"): ALL,
    ("PUT", "/organization"): [401, 403, 403, 403, 403, 403, 403, 200],
    ("GET", "/users"): [401, 403, 403, 403, 403, 200, 403, 200],
    ("POST", "/users"): [401, 403, 403, 403, 403, 422, 403, 422],
    ("GET", "/users/lookup"): [401, 403, 403, 200, 200, 200, 403, 200],
    ("GET", "/users/{user_id}"): [401, 403, 403, 403, 403, 200, 403, 200],
    ("PATCH", "/users/{user_id}"): [401, 403, 403, 403, 403, 200, 403, 200],
    ("POST", "/users/{user_id}/reset-password"): [401, 403, 403, 403, 403, 403, 403, 200],
    ("GET", "/teams"): [401, 403, 403, 200, 200, 403, 403, 200],
    ("GET", "/teams/options"): ALL,
    ("POST", "/teams"): [401, 403, 403, 403, 422, 403, 403, 422],
    ("PATCH", "/teams/{team_id}"): [401, 403, 403, 403, 200, 403, 403, 200],
    ("GET", "/teams/{team_id}/members"): [401, 404, 403, 200, 200, 404, 404, 200],
    ("PUT", "/teams/{team_id}/members"): [401, 404, 403, 200, 200, 404, 404, 200],
    ("DELETE", "/teams/{team_id}/members/{user_id}"): [401, 404, 403, 200, 200, 404, 404, 200],
    ("GET", "/roles"): [401, 403, 403, 403, 403, 200, 403, 200],
    ("POST", "/roles"): [401, 403, 403, 403, 403, 403, 403, 422],
    ("GET", "/roles/permissions"): [401, 403, 403, 403, 403, 403, 403, 200],
    ("PUT", "/roles/{role_id}"): [401, 403, 403, 403, 403, 403, 403, 404],
    ("DELETE", "/roles/{role_id}"): [401, 403, 403, 403, 403, 403, 403, 404],
    ("GET", "/audit-logs"): [401, 403, 403, 403, 403, 403, 200, 200],
}
# 登录本身，以及只影响自己的操作，另有测试
SELF_SERVICE = {("POST", "/auth/login"), ("POST", "/auth/logout"), ("POST", "/auth/change-password")}
BODIES = {
    ("PUT", "/organization"): {"name": "企业"},
    ("PATCH", "/users/{user_id}"): {"display_name": "新名字"},
    ("POST", "/users/{user_id}/reset-password"): {"new_password": "Another-pass-1"},
    ("PATCH", "/teams/{team_id}"): {"description": "x"},
    ("PUT", "/roles/{role_id}"): {"name": "x"},
}


def test_matrix_covers_every_endpoint():
    from app.main import app

    prefixes = (
        "/api/v1/auth",
        "/api/v1/users",
        "/api/v1/teams",
        "/api/v1/roles",
        "/api/v1/organization",
        "/api/v1/audit",
    )
    real = {
        (m.upper(), p.removeprefix("/api/v1"))
        for p, ops in app.openapi()["paths"].items()
        if p.startswith(prefixes)
        for m in ops
    }
    assert real == set(MATRIX) | SELF_SERVICE


async def test_permission_matrix(admin, as_user, custom):
    t = await team(admin, "team-a")
    target = await make_user("target", "member")
    await admin.put(f"/teams/{t}/members", {"user_id": target})
    people = {
        "none": await custom("nobody1", "execution:view_all"),
        "member": await as_user("mem1", "member", t, admin=admin),
        "lead": await as_user("lead1", "member", t, admin=admin, lead=True),
        "teammgr": await custom("tmgr1", "team:manage"),
        "hr": await custom("hr1", "user:manage", "agent:use"),
        "auditor": await custom("aud1", "audit:view"),
        "admin": admin,
    }
    async with new_http() as anon:
        for (method, path), expected in MATRIX.items():
            url = path.replace("{team_id}", t).replace("{user_id}", target).replace("{role_id}", ZERO)
            params = {"username": "target"} if path.endswith("lookup") else None
            for who, want in zip(WHO, expected, strict=True):
                body = BODIES.get((method, path), {"user_id": target} if path.endswith("/members") else {})
                http = anon if who == "anon" else people[who].http
                if method == "DELETE" and path.endswith("{user_id}"):
                    await admin.put(f"/teams/{t}/members", {"user_id": target})
                r = await http.request(method, "/api/v1" + url, json=None if method == "GET" else body, params=params)
                assert r.status_code == want, f"{who} {method} {path}: 期望 {want} 实际 {r.status_code} {r.text}"


async def test_every_endpoint_rejects_anonymous():
    """全平台：没登录一律 401，不能先暴露参数错误。"""
    import re

    from app.main import app

    async with new_http() as h:
        for path, ops in app.openapi()["paths"].items():
            url = re.sub(r"\{\w+\}", ZERO, path)
            for m in ops:
                if path.endswith("/auth/login"):
                    continue
                r = await h.request(m.upper(), url, json=None if m == "get" else {})
                assert r.status_code == 401, f"{m} {path} -> {r.status_code}"


# ---- 团队边界 ----


async def test_team_manager_cannot_enter_teams(plat, custom):
    m = await custom("mgr1", "team:manage", "agent:use")
    accomplice = await make_user("friend", "member")
    await plat.published()
    for role in ("member", "lead"):
        await m.put(f"/teams/{plat.team_a}/members", {"user_id": m.user_id, "member_role": role}, expect=403)
    assert await m.get("/agents/usable") == []
    await m.put(f"/teams/{plat.team_a}/members", {"user_id": accomplice})
    # 加别人可以，但会留下审计
    logs = await plat.admin.get("/audit-logs", params={"keyword": "team.put_member"})
    assert any(x["username"] == "mgr1" and x["detail"]["user"] == accomplice for x in logs["items"])


async def test_lead_limited_to_own_team_and_plain_members(admin, as_user):
    a, b = await team(admin, "team-a"), await team(admin, "team-b")
    lead = await as_user("lead1", "member", a, admin=admin, lead=True)
    other = await as_user("lead2", "member", a, admin=admin, lead=True)
    plain = await make_user("plain", "member")
    await lead.put(f"/teams/{a}/members", {"user_id": plain})
    await lead.put(f"/teams/{a}/members", {"user_id": plain, "member_role": "lead"}, expect=403)
    await lead.put(f"/teams/{a}/members", {"user_id": other.user_id, "member_role": "member"}, expect=403)
    await lead.put(f"/teams/{a}/members", {"user_id": lead.user_id, "member_role": "member"}, expect=403)
    await lead.delete(f"/teams/{a}/members/{other.user_id}", expect=403)
    await lead.delete(f"/teams/{a}/members/{lead.user_id}", expect=403)
    await lead.delete(f"/teams/{a}/members/{plain}")
    for method, path, body in (("GET", "", None), ("PUT", "", {"user_id": plain}), ("DELETE", f"/{plain}", None)):
        await lead.call(method, f"/teams/{b}/members{path}", json=body, expect=404)
    await lead.patch(f"/teams/{a}", {"name": "x"}, expect=403)
    assert [t["id"] for t in (await lead.get("/teams"))["items"]] == [a]
    assert [u["username"] for u in await lead.get("/users/lookup", params={"username": "PLAIN"})] == ["plain"]
    assert await lead.get("/users/lookup", params={"username": "pla"}) == [], "只能精确查找，不能浏览"


async def test_disabled_team_gives_no_access(plat, worker, as_user):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin, lead=True)
    a = await plat.published()
    c = await start(alice, a["id"], plat.team_a)
    e = await ask(alice, c, "x")
    await plat.admin.patch(f"/teams/{plat.team_a}", {"status": "disabled"})
    assert (await alice.get("/auth/me"))["teams"] == []
    assert await alice.get("/agents/usable") == []
    await alice.get(f"/conversations/{c}/messages", expect=404)
    await alice.post(f"/conversations/{c}/messages", {"content": "x"}, expect=404)
    await alice.get(f"/executions/{e['id']}", expect=404)
    await alice.get(f"/teams/{plat.team_a}/members", expect=404)
    await plat.admin.patch(f"/teams/{plat.team_a}", {"status": "active"})
    await alice.get(f"/conversations/{c}/messages")


async def _run_queued(plat, alice, change):
    from app.modules.execution.executor import ExecutionRunner, claim

    a = await plat.published()
    await send(alice, await start(alice, a["id"], plat.team_a), "x")
    await change()
    e = await claim("w")
    await ExecutionRunner(e, "w").run()
    return await plat.admin.get(f"/executions/{e.id}")


@pytest.mark.parametrize("case", ["team_disabled", "user_disabled", "role_removed"])
async def test_queued_task_rechecks_permission(plat, as_user, case):
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)

    async def change():
        if case == "team_disabled":
            await plat.admin.patch(f"/teams/{plat.team_a}", {"status": "disabled"})
        else:
            body = {"status": "disabled"} if case == "user_disabled" else {"role_ids": []}
            await plat.admin.patch(f"/users/{alice.user_id}", body)

    r = await _run_queued(plat, alice, change)
    assert r["status"] == "FAILED" and r["error_code"] == "FORBIDDEN"


async def test_knowing_team_id_is_not_permission(plat, as_user):
    """知道团队编号、自称属于它，都没有用。"""
    bob = await as_user("bob", "agent_developer", plat.team_b, admin=plat.admin)
    a = await plat.published()
    await bob.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a}, expect=404)
    await bob.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_b}, expect=404)
    await bob.get("/tools/options", params={"team_id": plat.team_a}, expect=404)
    await bob.get("/skills/options", params={"team_id": plat.team_a}, expect=404)
    await bob.post("/agents", a["_body"] | {"code": "bob-1", "team_id": plat.team_a}, expect=404)


async def test_cannot_create_in_missing_or_disabled_team(plat):
    body = {"name": "z", "runtime_type": "generic", "model_route_id": plat.routes["generic"]}
    await plat.admin.post("/agents", body | {"code": "z1", "team_id": ZERO}, expect=400)
    await plat.admin.patch(f"/teams/{plat.team_b}", {"status": "disabled"})
    await plat.admin.post("/agents", body | {"code": "z2", "team_id": plat.team_b}, expect=400)


# ---- 账号 ----


async def test_hr_cannot_take_over_team_accounts(admin, as_user, custom):
    t = await team(admin, "team-a")
    alice = await as_user("alice", "member", t, admin=admin)
    fresh = await make_user("fresh", "member")
    hr = await custom("hr1", "user:manage", "agent:use")
    url = f"/users/{alice.user_id}/reset-password"
    await hr.post(url, {"new_password": "Takeover-pass1"}, expect=403)
    await admin.patch(f"/teams/{t}", {"status": "disabled"})
    await hr.post(url, {"new_password": "Takeover-pass1"}, expect=403)
    await hr.post(f"/users/{fresh}/reset-password", {"new_password": "Helpdesk-pass1"})
    await alice.get("/auth/me")


async def test_last_admin_survives_race(admin, as_user, db):
    b = await as_user("root2", "platform_admin")
    rs = await asyncio.gather(
        admin.http.patch(f"/api/v1/users/{b.user_id}", json={"status": "disabled"}),
        b.http.patch(f"/api/v1/users/{admin.user_id}", json={"role_ids": []}),
    )
    assert sorted(r.status_code for r in rs)[0] == 200 and any(r.status_code != 200 for r in rs)
    left = await db.scalar(
        text("""select count(*) from sys_user u join sys_user_role ur on ur.user_id=u.id
        join sys_role r on r.id=ur.role_id where r.code='platform_admin' and u.status='active'""")
    )
    assert left == 1


async def test_custom_admin_role_cannot_strip_last_admin(admin, db):
    role = await admin.post("/roles", {"code": "boss", "name": "b", "permissions": ["system:admin", "role:manage"]})
    await db.execute(text("delete from sys_user_role"))
    await db.execute(
        text("insert into sys_user_role(id,user_id,role_id) values (gen_random_uuid(),:u,:r)"),
        {"u": admin.user_id, "r": role["id"]},
    )
    await db.commit()
    await admin.put(f"/roles/{role['id']}", {"name": "b", "permissions": ["role:manage"]}, expect=400)


async def test_username_is_case_insensitive(admin, db):
    await admin.post("/users", {"username": "ROOT", "display_name": "x", "password": PASSWORD}, expect=409)
    http = await login("Root")
    assert (await http.get("/api/v1/auth/me")).json()["data"]["username"] == "root"
    await http.aclose()
    with pytest.raises(Exception, match="uq_sys_user_username_lower"):
        await db.execute(
            text(
                "insert into sys_user(id,username,display_name,password_hash,status,must_change_password) "
                "values (gen_random_uuid(),'ROOT','x','x','active',false)"
            )
        )


async def test_single_organization(db):
    with pytest.raises(Exception, match="uq_sys_organization_single"):
        await db.execute(
            text("insert into sys_organization(id,name,code,description) values (gen_random_uuid(),'b','b','')")
        )


async def test_parallel_guessing_is_limited():
    await make_user("victim", "member")
    async with new_http() as h:
        body = [{"username": "victim", "password": f"bad{i}"} for i in range(30)]
        rs = await asyncio.gather(*(h.post("/api/v1/auth/login", json=b) for b in body))
    assert sum(r.status_code == 401 for r in rs) == 5


async def test_disabled_account_rejected_even_with_live_session(as_user, db):
    u = await as_user("alice")
    # 直接改数据库，登录会话还在，只能靠每次请求的账号检查拦住
    await db.execute(text("update sys_user set status='disabled' where username='alice'"))
    await db.commit()
    await u.get("/auth/me", expect=401)


async def test_user_detail_shows_associations(admin, as_user):
    t = await team(admin, "team-a")
    u = await as_user("alice", "member", t, admin=admin, lead=True)
    d = await admin.get(f"/users/{u.user_id}")
    assert d["teams"] == [{"id": t, "name": "team-a", "member_role": "lead"}]
    assert d["permissions"] == ["agent:use"] and len(d["role_ids"]) == 1 and "password_hash" not in d


async def test_permission_change_takes_effect_immediately(admin, as_user):
    u = await as_user("alice", "platform_admin")
    await u.get("/users")
    await admin.patch(f"/users/{u.user_id}", {"role_ids": []})
    await u.get("/users", expect=403)


# ---- 审计 ----


async def test_denied_access_is_audited_once(plat, as_user):
    bob = await as_user("bob", "member", plat.team_b, admin=plat.admin)
    a = await plat.published()
    for _ in range(5):
        await bob.get("/users", expect=403)
    await bob.post("/conversations", {"agent_id": a["id"], "team_id": plat.team_a}, expect=404)
    logs = (await plat.admin.get("/audit-logs", params={"keyword": "access.denied"}))["items"]
    assert sorted(x["detail"]["path"] for x in logs) == ["/api/v1/conversations", "/api/v1/users"]
    assert all(x["username"] == "bob" and x["outcome"] == "failure" for x in logs)


async def test_audit_failure_does_not_break_response(as_user, monkeypatch):
    u = await as_user("alice")
    monkeypatch.setattr(audit, "get_redis", lambda: (_ for _ in ()).throw(ConnectionError()))
    await u.get("/users", expect=403)


async def test_audit_masks_nested_secrets(db):
    audit.record(db, None, "x", "y", changes={"api_key": "PLAIN1", "list": [{"Password": "PLAIN2"}], "name": "ok"})
    await db.commit()
    detail = await db.scalar(text("select detail::text from audit_log where action='x'"))
    assert "PLAIN" not in detail and "ok" in detail


async def test_identity_operations_are_audited(admin, as_user):
    t = await team(admin, "team-a")
    u = await as_user("alice", "member", t, admin=admin)
    await admin.patch(f"/users/{u.user_id}", {"display_name": "x"})
    await admin.post(f"/users/{u.user_id}/reset-password", {"new_password": "Another-pass-1"})
    await admin.delete(f"/teams/{t}/members/{u.user_id}")
    await admin.put("/organization", {"name": "新名"})
    got = {x["action"] for x in (await admin.get("/audit-logs", params={"size": 100}))["items"]}
    assert got >= {
        "auth.login",
        "team.create",
        "team.put_member",
        "user.update",
        "user.reset_password",
        "team.remove_member",
        "org.update",
    }


# ---- 架构约束 ----

PRIVATE = {"identity", "organization", "permission", "audit", "model"}


def test_modules_do_not_touch_each_others_tables():
    """这些模块的表，别的模块只能通过 public.py 使用。"""
    root = Path(__file__).resolve().parents[1] / "app"
    # db/models.py 给 Alembic 登记表；bootstrap.py 是部署时的初始化脚本
    allowed = {root / "db" / "models.py", root / "bootstrap.py"}
    bad = []
    for f in root.rglob("*.py"):
        if f in allowed:
            continue
        for node in ast.walk(ast.parse(f.read_text("utf-8"))):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            if isinstance(node, ast.ImportFrom):
                names += [f"{node.module}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            for n in names:
                p = n.split(".")
                if p[:2] == ["app", "modules"] and len(p) > 3 and p[2] in PRIVATE and p[3] == "models":
                    if f.parent != root / "modules" / p[2]:
                        bad.append(f"{f.relative_to(root)} -> {n}")
    assert not bad, sorted(set(bad))


def test_api_layer_has_no_queries():
    root = Path(__file__).resolve().parents[1] / "app" / "modules"
    for m in PRIVATE:
        src = (root / m / "api.py").read_text("utf-8")
        for word in ("select(", "db.add", "db.commit", "db.execute", "db.scalar", "paginate("):
            assert word not in src, f"{m}/api.py 里有 {word}"
