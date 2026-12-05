import asyncio
import json
import uuid

import pytest
from platform_kit import ask, send, start, wait_done, wait_status
from platform_kit import stream as read_stream
from sqlalchemy import text, update

from app.db.redis import get_redis
from app.modules.execution import states, stream
from app.modules.execution.executor import ExecutionRunner, claim, reap
from app.modules.execution.models import Execution
from app.modules.runtime import registry
from app.modules.runtime.base import AgentRuntime, RuntimeResult


class ScriptedRuntime(AgentRuntime):
    """Mock Runtime：按脚本运行，用来测执行引擎本身。"""

    runtime_type = "generic"

    def __init__(self, fn):
        self.fn = fn

    async def run(self, req, sink, tools):
        return await self.fn(req, sink, tools)


@pytest.fixture
def mock_runtime(monkeypatch):
    def install(fn):
        monkeypatch.setitem(registry._runtimes, "generic", ScriptedRuntime(fn))

    return install


@pytest.fixture
async def alice(plat, as_user):
    return await as_user("alice", "member", plat.team_a, admin=plat.admin)


async def conv_of(plat, user, **kw):
    a = await plat.published(**kw)
    return a, await start(user, a["id"], plat.team_a)


async def test_crash_is_recorded_without_leaking(plat, worker, alice, mock_runtime):
    async def boom(*_):
        raise ValueError("internal sk-secret-value-123456")

    mock_runtime(boom)
    _, c = await conv_of(plat, alice)
    e = await ask(alice, c, "x")
    assert e["status"] == "FAILED" and e["error_code"] == "INTERNAL_ERROR" and "secret" not in json.dumps(e)


async def test_cancel_queued_without_worker(plat, alice):
    _, c = await conv_of(plat, alice)
    eid = await send(alice, c, "x")
    r = await alice.post(f"/executions/{eid}/cancel")
    assert r["status"] == "CANCELLED"
    assert await claim("w") is None, "已取消的任务不能再被领取"


async def test_unstoppable_job_is_not_reported_cancelled(plat, worker, alice, mock_runtime, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "cancel_grace_seconds", 1)
    release = asyncio.Event()

    async def stubborn(req, sink, tools):
        await sink.text_delta("…")
        while not release.is_set():
            try:
                await asyncio.sleep(0.1)
            except asyncio.CancelledError:
                pass
        return RuntimeResult("终于结束")

    mock_runtime(stubborn)
    _, c = await conv_of(plat, alice)
    eid = await send(alice, c, "x")
    await wait_status(alice, eid, "RUNNING")
    await alice.post(f"/executions/{eid}/cancel")
    e = await wait_done(alice, eid)
    release.set()
    assert e["status"] == "FAILED" and e["error_code"] == "CANCEL_UNCONFIRMED" and e["terminated_at"] is None
    await asyncio.sleep(0.5)
    assert (await alice.get(f"/executions/{eid}"))["status"] == "FAILED", "迟到的结果不能覆盖状态"


async def test_finish_before_cancel_stays_completed(plat, worker, alice, mock_runtime):
    async def quick(*_):
        return RuntimeResult("好")

    mock_runtime(quick)
    _, c = await conv_of(plat, alice)
    e = await ask(alice, c, "x")
    await alice.post(f"/executions/{e['id']}/cancel", expect=409)
    assert (await alice.get(f"/executions/{e['id']}"))["status"] == "COMPLETED"


async def test_worker_lost(plat, alice, db):
    _, c = await conv_of(plat, alice)
    eid = await send(alice, c, "x")
    e = await claim("dead-worker")
    assert str(e.id) == eid
    await db.execute(update(Execution).values(lease_expires_at=text("now() - interval '1 minute'")))
    await db.commit()
    assert await reap() == 1
    d = await alice.get(f"/executions/{eid}")
    assert d["status"] == "FAILED" and d["error_code"] == "WORKER_LOST"
    # 失联的 Worker 复活后也不能改结果
    await ExecutionRunner(e, "dead-worker")._finalize(
        __import__("app.modules.execution.executor", fromlist=["_Outcome"])._Outcome("COMPLETED", "晚了"), True
    )
    assert (await alice.get(f"/executions/{eid}"))["status"] == "FAILED"


async def test_two_workers_never_claim_same(plat, alice):
    for _ in range(4):
        _, c = await conv_of(plat, alice)
        await send(alice, c, "x")
    got = await asyncio.gather(*(claim(f"w{i}") for i in range(8)))
    ids = [e.id for e in got if e]
    assert len(ids) == len(set(ids)) == 4


async def test_stuck_pending_is_requeued(plat, alice, db):
    _, c = await conv_of(plat, alice)
    await send(alice, c, "x")
    await db.execute(update(Execution).values(status="PENDING", created_at=text("now() - interval '5 minutes'")))
    await db.commit()
    await reap()
    assert await claim("w")


async def test_one_active_execution_per_conversation(plat, alice):
    _, c = await conv_of(plat, alice)
    await send(alice, c, "x")
    r = await alice.post(f"/conversations/{c}/messages", {"content": "y"}, expect=409)
    assert r["code"] == "EXECUTION_ACTIVE"
    await alice.delete(f"/conversations/{c}", expect=409)


async def test_version_pinning(plat, worker, alice, db):
    a, c = await conv_of(plat, alice, system_prompt="版本一")
    e1 = await ask(alice, c, "x")
    await plat.admin.put(
        f"/agents/{a['id']}", a["_body"] | {"system_prompt": "版本二", "expected_revision": a["revision"] + 1}
    )
    e2 = await ask(alice, c, "y")
    assert e2["agent_version_id"] == e1["agent_version_id"], "没发布的修改不能生效"
    await plat.admin.post(f"/agents/{a['id']}/publish", {"expected_revision": a["revision"] + 2})
    e3 = await ask(alice, c, "z")
    assert (e1["agent_version_no"], e3["agent_version_no"]) == (1, 2)
    again = await alice.get(f"/executions/{e1['id']}")
    assert again["agent_version_id"] == a["version"]["id"]
    vs = await plat.admin.get(f"/agents/{a['id']}/versions")
    assert [v["system_prompt"] for v in vs] == ["版本二", "版本一"]
    for sql in ("update agent_version set system_prompt='x'", "delete from agent_version"):
        with pytest.raises(Exception, match="immutable"):
            await db.execute(text(sql))
        await db.rollback()


async def test_stream_resume_and_replay_after_expiry(plat, worker, alice):
    _, c = await conv_of(plat, alice)
    e = await ask(alice, c, "你好")
    full = await read_stream(alice, e["id"])
    rows = await stream.read(uuid.UUID(e["id"]), "0", 1)
    r = await alice.http.get(f"/api/v1/executions/{e['id']}/stream", headers={"Last-Event-ID": rows[-2][0]})
    assert r.text.count("event: ") == 1 and "event: done" in r.text
    await get_redis().flushdb()
    from conftest import login

    alice.http = await login("alice")
    replay = await read_stream(alice, e["id"])
    assert replay[-1] == full[-1] and any(k == "status" and d.get("text") for k, d in replay)


async def test_stream_bad_last_event_id(plat, worker, alice):
    _, c = await conv_of(plat, alice)
    e = await ask(alice, c, "x")
    r = await alice.http.get(f"/api/v1/executions/{e['id']}/stream", headers={"Last-Event-ID": "$; DROP"})
    assert r.status_code == 400


async def test_illegal_transition_rejected(db):
    with pytest.raises(ValueError):
        await states.transition(db, uuid.uuid4(), "RUNNING", frm={"COMPLETED"})


async def test_disabled_model_and_agent(plat, worker, alice):
    """已发布的版本锁定了模型：停用路由不影响它，停用模型才会挡住。"""
    a, c = await conv_of(plat, alice)
    await plat.admin.patch(f"/models/routes/{plat.routes['generic']}", {"status": "disabled"})
    assert (await ask(alice, c, "路由停用了"))["status"] == "COMPLETED"
    d = next(x for x in (await plat.admin.get("/models/deployments"))["items"] if x["name"] == "generic")
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"status": "disabled"})
    r = await alice.post(f"/conversations/{c}/messages", {"content": "x"}, expect=400)
    assert r["code"] == "MODEL_DISABLED"
    await plat.admin.patch(f"/models/deployments/{d['id']}", {"status": "enabled"})
    await plat.admin.post(f"/agents/{a['id']}/disable")
    await alice.post(f"/conversations/{c}/messages", {"content": "x"}, expect=404)
    await plat.admin.post(f"/agents/{a['id']}/enable")
    assert (await ask(alice, c, "x"))["status"] == "COMPLETED"


async def test_usage_day_uses_local_timezone(plat, worker, alice, db):
    _, c = await conv_of(plat, alice)
    await ask(alice, c, "x")
    # 国际时间昨天 17 点，是中国时间今天凌晨 1 点
    await db.execute(
        text(
            "update model_call set created_at = date_trunc('day', now() at time zone 'UTC') at time zone 'UTC' - interval '7 hours'"
        )
    )
    await db.commit()
    today = await db.scalar(text("select (date_trunc('day', now() at time zone 'UTC'))::date"))
    assert (await plat.admin.get("/monitoring/usage"))["daily"][0]["day"] == str(today)


async def test_usage_stats(plat, worker, alice):
    _, c = await conv_of(plat, alice, tools=["add"])
    await ask(alice, c, "add 1 2")
    u = await plat.admin.get("/monitoring/usage")
    assert u["daily"][0] | {"day": 0} == {"day": 0, "calls": 2, "input_tokens": 22, "output_tokens": 14}
    assert u["by_model"][0]["name"] == "generic" and u["tools"][0] == {"name": "add", "calls": 1, "failures": 0}
    await alice.get("/monitoring/usage", expect=403)
