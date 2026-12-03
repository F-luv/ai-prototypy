import pytest
from conftest import PASSWORD, login, make_user, new_http
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app import bootstrap
from app.core.errors import AppError
from app.db.session import get_sessionmaker


async def test_login_me_logout(admin):
    me = await admin.get("/auth/me")
    assert me["username"] == "root" and "system:admin" in me["permissions"]
    assert "password" not in str(me).replace("must_change_password", "")
    await admin.post("/auth/logout")
    await admin.get("/auth/me", expect=401)


async def test_logout_really_revokes_the_token(as_user):
    u = await as_user("u1")
    token = u.http.cookies["aap_session"]
    await u.post("/auth/logout")
    async with new_http() as h:
        r = await h.get("/api/v1/auth/me", headers={"Cookie": f"aap_session={token}"})
        assert r.status_code == 401


async def test_login_lockout():
    await make_user("victim", "member")
    async with new_http() as h:
        for _ in range(5):
            r = await h.post("/api/v1/auth/login", json={"username": "victim", "password": "bad"})
            assert r.status_code == 401
        r = await h.post("/api/v1/auth/login", json={"username": "victim", "password": PASSWORD})
        assert r.status_code == 429


async def test_csrf_header_required(admin):
    r = await admin.http.post("/api/v1/teams", json={}, headers={"X-Requested-With": "x"})
    assert r.status_code == 403 and r.json()["code"] == "CSRF_CHECK_FAILED"


async def test_member_cannot_manage(as_user):
    u = await as_user("u1")
    for path in ("/users", "/teams", "/audit-logs", "/roles", "/roles/permissions"):
        await u.get(path, expect=403)


async def test_disable_user_kills_session(admin, as_user):
    u = await as_user("u1")
    await admin.patch(f"/users/{u.user_id}", {"status": "disabled"})
    await u.get("/auth/me", expect=401)


async def test_new_user_must_change_password(admin):
    await admin.post("/users", {"username": "newbie", "display_name": "新人", "password": PASSWORD})
    http = await login("newbie")
    r = await http.get("/api/v1/teams/options")
    assert r.status_code == 403 and r.json()["code"] == "PASSWORD_CHANGE_REQUIRED"
    r = await http.post("/api/v1/auth/change-password", json={"old_password": PASSWORD, "new_password": "Fresh-pass-9"})
    assert r.status_code == 200
    assert (await http.get("/api/v1/auth/me")).status_code == 401
    await http.aclose()


async def test_no_privilege_escalation(admin, as_user):
    role = await admin.post(
        "/roles", {"code": "hr_role", "name": "人事", "permissions": ["user:manage", "role:manage", "agent:use"]}
    )
    uid = (
        await admin.post(
            "/users", {"username": "hr1", "display_name": "hr1", "password": PASSWORD, "role_ids": [role["id"]]}
        )
    )["id"]
    from app.modules.identity.models import User

    async with get_sessionmaker()() as s:
        import uuid

        (await s.get(User, uuid.UUID(uid))).must_change_password = False
        await s.commit()
    from conftest import Api

    hr = Api(await login("hr1"), uid)
    admin_role = next(r for r in await hr.get("/roles") if r["code"] == "platform_admin")
    await hr.post(
        "/users",
        {"username": "evil", "display_name": "e", "password": PASSWORD, "role_ids": [admin_role["id"]]},
        expect=403,
    )
    await hr.post("/roles", {"code": "evil_role", "name": "e", "permissions": ["system:admin"]}, expect=403)
    await hr.put(f"/roles/{role['id']}", {"name": "e", "permissions": ["system:admin"]}, expect=403)
    await hr.post(f"/users/{admin.user_id}/reset-password", {"new_password": "Hacked-pass-1"}, expect=403)
    await hr.patch(f"/users/{admin.user_id}", {"status": "disabled"}, expect=403)
    await hr.http.aclose()


async def test_audit_written_and_immutable(admin, db):
    await admin.post("/teams", {"name": "甲队", "code": "team-a"})
    logs = await admin.get("/audit-logs", params={"keyword": "team.create"})
    assert logs["total"] == 1 and logs["items"][0]["username"] == "root"
    with pytest.raises(DBAPIError, match="immutable"):
        await db.execute(text("update audit_log set action='x'"))


async def test_bootstrap_admin_needs_password():
    async with get_sessionmaker()() as s:
        with pytest.raises(AppError):
            await bootstrap.ensure_admin(s, "boss", None)
    async with get_sessionmaker()() as s:
        assert await bootstrap.ensure_admin(s, "boss", "Strong-pass-1")
    async with get_sessionmaker()() as s:
        assert not await bootstrap.ensure_admin(s, "boss2", "Strong-pass-1")


async def test_validation_error_never_echoes_input():
    async with new_http() as h:
        r = await h.post("/api/v1/auth/login", json={"username": "a", "password": "SECRET-VALUE" * 50})
        assert r.status_code == 422 and "SECRET-VALUE" not in r.text
