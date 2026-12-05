"""执行内容只有本人能看：管理员和负责人只能看运行数据。"""

import json
import re
import uuid

import pytest
from conftest import PASSWORD, login
from platform_kit import ask, revision, start, stream
from sqlalchemy import text

from app.db.session import get_sessionmaker
from app.main import app
from app.modules.execution import service
from app.modules.execution.models import ExecutionEvent, ModelCall, ToolCall

BODY = "绝密内容7788"
KEYS = ("sk-leak-12345678", "hunter2222", "Zx9-inner-pw")
ZERO = str(uuid.UUID(int=0))


@pytest.fixture
async def scene(plat, worker, as_user, db):
    """alice 的一次执行：先真实跑一遍工具，再补上各种可能夹带内容的记录。"""
    alice = await as_user("alice", "member", plat.team_a, admin=plat.admin)
    lead = await as_user("lead", "member", plat.team_a, admin=plat.admin, lead=True)
    agent = await plat.published("generic", ["add"])
    conv = await start(alice, agent["id"], plat.team_a)
    e = await ask(alice, conv, "add 2 40")
    eid, model = uuid.UUID(e["id"]), uuid.UUID(e["model_id"])
    tool = uuid.UUID(plat.tools["add"])
    leak = f"{BODY} api_key={KEYS[0]}"
    for status in ("SUCCESS", "FAILED", "DENIED", "PENDING_APPROVAL"):
        db.add(
            ToolCall(
                execution_id=eid, tool_id=tool, server_code="demo", tool_name="add", status=status,
                arguments={"q": BODY, "password": KEYS[1], "deep": [{"x": f'{{"token": "{KEYS[2]}"}}'}]},
                result=leak, error_message=leak if status != "SUCCESS" else None, duration_ms=5,
            )
        )  # fmt: skip
    # 模型编出来的工具名
    db.add(ToolCall(execution_id=eid, tool_name=BODY, arguments={"_raw": BODY}, status="DENIED"))
    db.add(ModelCall(execution_id=eid, deployment_id=model, model_name="m", status="error", error_message=leak))
    payloads = {
        "note": {"text": leak},
        "status": {"status": "FAILED", "error_code": "MODEL_ERROR", "error_message": leak, "text": leak},
        "tool_call": {"id": ZERO, "server": "", "tool_name": BODY, "status": "DENIED", "summary": leak, "args": BODY},
        "model_call": {"model_name": "m", "status": "error", "input_tokens": 1, "output_tokens": 2, "raw": BODY},
        "step": {"label": "思考", "detail": BODY},
        "future": {"anything": BODY},
    }
    for n, (kind, p) in enumerate(payloads.items()):
        db.add(ExecutionEvent(execution_id=eid, seq=1000 + n, event_type=kind, payload=p))
    await db.execute(
        text("update execution set status='FAILED', error_code='MODEL_ERROR', error_message=:m, result=:m where id=:i"),
        {"m": leak, "i": eid},
    )
    await db.execute(text("update message set content=:m where role='assistant'"), {"m": leak})
    await db.execute(text("update conversation set title=:m"), {"m": BODY})
    await db.commit()
    return plat, alice, lead, agent, conv, e["id"]


def everything(agent, conv, eid, plat):
    """全平台所有查询接口，用真实的 ID。"""
    ids = {
        "execution_id": eid, "conversation_id": conv, "agent_id": agent["id"],
        "tool_id": plat.tools["add"], "team_id": plat.team_a,
    }  # fmt: skip
    for path, ops in app.openapi()["paths"].items():
        if "get" in ops and not path.endswith("/stream"):
            yield re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1), ZERO), path)


async def test_managers_see_metadata_not_content(scene, as_user):
    plat, alice, lead, agent, conv, eid = scene
    # 管理员就算也是这个团队的成员，仍然不能看别人的内容
    insider = await as_user("boss", "platform_admin", plat.team_a, admin=plat.admin)
    for who in (plat.admin, lead, insider):
        reached = 0
        for url in everything(agent, conv, eid, plat):
            r = await who.http.get(url, params={"size": 100, "team_id": plat.team_a, "username": "alice"})
            reached += r.status_code == 200
            assert BODY not in r.text and not any(k in r.text for k in KEYS), f"{url}: {r.text[:500]}"
        assert reached >= 10, reached
        await who.get(f"/executions/{eid}/stream", expect=404)
        # 运行数据照常能看
        d = await who.get(f"/executions/{eid}")
        assert (d["result"], d["content_visible"], d["is_owner"]) == (None, False, False)
        assert (d["status"], d["error_code"], d["error_message"]) == ("FAILED", "MODEL_ERROR", "模型服务出错")
        assert d["agent_name"] and d["username"] == "alice" and d["duration_ms"] is not None
        calls = await who.get(f"/executions/{eid}/tool-calls")
        assert all(c["arguments"] is None and c["result"] is None for c in calls)
        assert (calls[0]["tool_name"], calls[0]["server_code"], calls[0]["status"]) == ("add", "demo", "SUCCESS")
        assert {c["tool_name"] for c in calls} == {"add", "未知工具"}
        assert {c["error_message"] for c in calls if c["status"] == "FAILED"} == {"工具执行失败"}
        assert (await who.get(f"/executions/{eid}/model-calls"))[-1]["error_message"] == "模型服务出错"
        assert (await who.get("/executions"))["total"] == 1
    got = await plat.admin.get(f"/tools/{plat.tools['add']}/calls")
    assert got["total"] == 5 and not {"arguments", "result"} & set(got["items"][0])
    await lead.get(f"/tools/{plat.tools['add']}/calls", expect=403)


async def test_owner_sees_content_without_credentials(scene):
    plat, alice, _, agent, conv, eid = scene
    d = await alice.get(f"/executions/{eid}")
    assert d["content_visible"] and BODY in d["result"] and BODY in d["error_message"]
    calls = await alice.get(f"/executions/{eid}/tool-calls")
    assert calls[0]["arguments"] == {"a": 2, "b": 40} and calls[0]["result"] == "42"
    # 同一批写入的记录时间相同、顺序不定，所以按状态找
    failed = next(c for c in calls if c["status"] == "FAILED")
    assert failed["arguments"]["q"] == BODY and BODY in failed["result"]
    seen = [d, calls] + [await alice.get(f"/executions/{eid}/{x}") for x in ("events", "model-calls")]
    seen += [await alice.get("/executions"), await alice.get(f"/conversations/{conv}/executions")]
    assert not any(k in json.dumps(seen, ensure_ascii=False) for k in KEYS)


@pytest.mark.parametrize("live", [True, False])
async def test_stream_hides_credentials(scene, live):
    """实时流和过期后的数据库补发都要遮住。"""
    from app.db.redis import get_redis
    from app.modules.execution.stream import key, publish

    _, alice, *_, eid = scene
    await get_redis().delete(key(uuid.UUID(eid)))
    if live:
        await publish(uuid.UUID(eid), "note", {"text": f"{BODY} api_key={KEYS[0]}"})
        await publish(uuid.UUID(eid), "done", {"status": "FAILED"})
    out = json.dumps(await stream(alice, eid), ensure_ascii=False)
    assert BODY in out and KEYS[0] not in out


async def _drop_member(plat, alice, agent):
    await plat.admin.delete(f"/teams/{plat.team_a}/members/{alice.user_id}")


async def _disable_team(plat, alice, agent):
    await plat.admin.patch(f"/teams/{plat.team_a}", {"status": "disabled"})


async def _drop_role(plat, alice, agent):
    await plat.admin.patch(f"/users/{alice.user_id}", {"role_ids": []})


@pytest.mark.parametrize("change", [_drop_member, _disable_team, _drop_role])
async def test_owner_losing_access_loses_content(scene, change):
    plat, alice, _, agent, conv, eid = scene
    await change(plat, alice, agent)
    for sub in ("", "/events", "/tool-calls", "/model-calls", "/stream"):
        assert BODY not in (await alice.http.get(f"/api/v1/executions/{eid}{sub}")).text
    assert (await alice.http.get(f"/api/v1/conversations/{conv}/messages")).status_code in (403, 404)


async def test_owner_needs_agent_grant(scene, as_user):
    """乙队的授权被收回：乙队成员看不到内容；重新授权后恢复。"""
    plat, _, _, agent, *_ = scene
    bob = await as_user("bob", "member", plat.team_b, admin=plat.admin)

    async def put(teams):
        body = agent["_body"] | {"grant_team_ids": teams, "expected_revision": await revision(agent["id"])}
        await plat.admin.put(f"/agents/{agent['id']}", body)

    await put([plat.team_b])
    conv = await start(bob, agent["id"], plat.team_b)
    eid = (await ask(bob, conv, "你好乙队"))["id"]
    assert "你好乙队" in (await bob.get(f"/executions/{eid}"))["result"]
    await put([])
    d = await bob.get(f"/executions/{eid}")
    assert (d["is_owner"], d["content_visible"], d["result"]) == (True, False, None)
    assert "你好乙队" not in json.dumps(await bob.get(f"/executions/{eid}/events"), ensure_ascii=False)
    await bob.get(f"/executions/{eid}/stream", expect=404)
    await bob.get(f"/conversations/{conv}/messages", expect=404)
    assert (await bob.get("/conversations"))["total"] == 0
    await put([plat.team_b])
    assert (await bob.get(f"/executions/{eid}"))["content_visible"]
    assert (await bob.get("/conversations"))["total"] == 1


async def test_admin_owner_outside_team_loses_content(plat, worker):
    """管理员自己的对话也一样：离开团队后只剩运行数据。"""
    me = plat.admin.user_id
    await plat.admin.put(f"/teams/{plat.team_a}/members", {"user_id": me})
    a = await plat.published()
    e = await ask(plat.admin, await start(plat.admin, a["id"], plat.team_a), BODY)
    assert BODY in (await plat.admin.get(f"/executions/{e['id']}"))["result"]
    await plat.admin.delete(f"/teams/{plat.team_a}/members/{me}")
    d = await plat.admin.get(f"/executions/{e['id']}")
    assert d["is_owner"] and not d["content_visible"] and d["result"] is None


async def test_other_team_lead_sees_nothing(scene, as_user):
    plat, *_, eid = scene
    other = await as_user("leadb", "member", plat.team_b, admin=plat.admin, lead=True)
    for sub in ("", "/events", "/tool-calls", "/model-calls", "/stream"):
        await other.get(f"/executions/{eid}{sub}", expect=404)
    assert (await other.get("/executions"))["total"] == 0


async def test_open_stream_stops_after_grant_revoked(scene):
    """授权收回后，已打开的实时连接重新确认时也会失败。"""
    plat, alice, *_, eid = scene
    from app.core.errors import Concealed
    from app.modules.identity.public import get_account
    from app.modules.permission.context import load_context

    async with get_sessionmaker()() as db:
        ctx = await load_context(db, await get_account(db, uuid.UUID(alice.user_id)))
        await service.get_own(db, ctx, uuid.UUID(eid))
        other = uuid.UUID(plat.team_b)
        await db.execute(text("update agent_definition set team_id=:t"), {"t": other})
        with pytest.raises(Concealed):
            await service.get_own(db, ctx, uuid.UUID(eid))
        await db.rollback()


async def test_safe_model_errors_kept_for_managers(scene, db):
    plat, _, lead, *_, eid = scene
    await db.execute(text("update execution set error_message='密钥无效（401）' where id=:i"), {"i": uuid.UUID(eid)})
    await db.commit()
    assert (await lead.get(f"/executions/{eid}"))["error_message"] == "密钥无效（401）"


async def test_pending_password_blocks_every_business_endpoint(admin):
    """没改临时密码：除了看自己、改密码、登出，其他接口一律 403，连参数错误都不暴露。"""
    role = next(r for r in (await admin.get("/roles")) if r["code"] == "platform_admin")
    body = {"username": "newbie", "display_name": "新人", "password": PASSWORD, "role_ids": [role["id"]]}
    await admin.post("/users", body)
    http = await login("newbie")
    checked = 0
    for path, ops in app.openapi()["paths"].items():
        if path.startswith("/api/v1/auth/") or path.startswith("/health"):
            continue
        for m in ops:
            r = await http.request(m.upper(), re.sub(r"\{\w+\}", ZERO, path), json=None if m == "get" else {})
            assert r.status_code == 403 and r.json()["code"] == "PASSWORD_CHANGE_REQUIRED", f"{m} {path} {r.text}"
            checked += 1
    assert checked >= 70, checked
    open_ = sorted(p for p in app.openapi()["paths"] if p.startswith("/api/v1/auth/"))
    assert open_ == [f"/api/v1/auth/{x}" for x in ("change-password", "login", "logout", "me")]
    await http.aclose()
