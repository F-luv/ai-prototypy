"""真实的 Claude Agent SDK（含它的 CLI 子进程）和 OpenAI SDK，对接假模型服务。"""

import asyncio
import json
import os
import subprocess

import pytest
from platform_kit import KEY, ask, send, start, stream, wait_done, wait_event, wait_status
from sqlalchemy import select

from app.adapters.claude.runtime import build_env
from app.modules.conversation.models import Message

RUNTIMES = ["generic", "claude"]


@pytest.fixture
async def alice(plat, as_user):
    return await as_user("alice", "member", plat.team_a, admin=plat.admin)


def claude_children():
    out = subprocess.run(["pgrep", "-P", str(os.getpid()), "-fl", "claude"], capture_output=True, text=True).stdout
    return [x for x in out.splitlines() if "claude_agent_sdk" in x or "/claude " in x]


@pytest.mark.parametrize("rt", RUNTIMES)
async def test_multi_turn_stream_tokens(plat, worker, alice, rt):
    a = await plat.published(rt)
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, "你好")
    events = await stream(alice, eid)
    kinds = [k for k, _ in events]
    assert kinds[-1] == "done" and events[-1][1]["status"] == "COMPLETED"
    streamed = "".join(d["text"] for k, d in events if k == "text_delta")
    assert "第 1 轮：你好" in streamed and kinds.count("text_delta") > 1
    assert "SECRET-THOUGHT" not in json.dumps(events), "思考内容绝不能发给前端"
    e = await ask(alice, c, "再来")
    assert e["status"] == "COMPLETED", e
    assert "第 2 轮：再来" in e["result"], e["result"]
    assert e["output_tokens"] == 7 and e["input_tokens"] == 11
    msgs = await alice.get(f"/conversations/{c}/messages")
    assert [m["role"] for m in msgs] == ["user", "assistant"] * 2
    calls = await alice.get(f"/executions/{eid}/model-calls")
    assert len(calls) == 1 and calls[0]["status"] == "success" and calls[0]["stop_reason"] in ("stop", "end_turn")
    assert "SECRET-THOUGHT" not in json.dumps(await alice.get(f"/executions/{eid}/events"))


@pytest.mark.parametrize("rt", RUNTIMES)
async def test_tool_call(plat, worker, alice, rt):
    a = await plat.published(rt, ["add"])
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, "add 2 40")
    events = await stream(alice, eid)
    statuses = [d["status"] for k, d in events if k == "tool_call"]
    assert statuses == ["RUNNING", "SUCCESS"], events
    e = await alice.get(f"/executions/{eid}")
    assert e["status"] == "COMPLETED" and "工具返回：42" in e["result"], e
    t = (await alice.get(f"/executions/{eid}/tool-calls"))[0]
    assert (t["tool_name"], t["arguments"], t["result"]) == ("add", {"a": 2, "b": 40}, "42")
    assert len(await alice.get(f"/executions/{eid}/model-calls")) == 2
    assert e["output_tokens"] == 14


@pytest.mark.parametrize("rt", RUNTIMES)
async def test_only_bound_tools_visible_to_model(plat, worker, alice, rt, fake_llm):
    a = await plat.published(rt, ["echo"])
    c = await start(alice, a["id"], plat.team_a)
    e = await ask(alice, c, "add 1 1")
    assert "没有可用的 add 工具" in e["result"]
    assert [t.split("__")[-1] for t in fake_llm.app.state.last_tools] == ["echo"], fake_llm.app.state.last_tools


@pytest.mark.parametrize("rt", RUNTIMES)
@pytest.mark.parametrize("name", ["Bash", "Read", "demo__add", "mcp__aap__demo__add", "WebFetch"])
async def test_model_cannot_call_unbound_tools(plat, worker, alice, rt, name):
    a = await plat.published(rt, ["echo"])
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, f"call {name}")
    await wait_done(alice, eid)
    for t in await alice.get(f"/executions/{eid}/tool-calls"):
        assert t["status"] == "DENIED", t


@pytest.mark.parametrize("rt", RUNTIMES)
async def test_revoked_tool_is_denied_at_call_time(plat, worker, alice, rt):
    a = await plat.published(rt, ["add"])
    await plat.admin.patch(f"/tools/{plat.tools['add']}", {"team_ids": []})
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, "add 1 1")
    await wait_done(alice, eid)
    assert [t["status"] for t in await alice.get(f"/executions/{eid}/tool-calls")] == ["DENIED"]


@pytest.mark.parametrize("rt", RUNTIMES)
async def test_tool_failure_recorded(plat, worker, alice, rt):
    a = await plat.published(rt, ["fail"])
    c = await start(alice, a["id"], plat.team_a)
    name = "demo__fail" if rt == "generic" else "mcp__aap__demo__fail"
    eid = await send(alice, c, f"call {name}")
    e = await wait_done(alice, eid)
    t = (await alice.get(f"/executions/{eid}/tool-calls"))[0]
    assert t["status"] == "FAILED" and t["error_message"] and e["status"] == "COMPLETED"


@pytest.mark.parametrize("rt", RUNTIMES)
async def test_model_error_recorded(plat, worker, alice, rt):
    a = await plat.published(rt)
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, "boom")
    events = await stream(alice, eid)
    assert events[-1] == ("done", {"status": "FAILED"})
    e = await alice.get(f"/executions/{eid}")
    assert e["status"] == "FAILED" and e["error_message"] and e["end_time"], e
    assert KEY not in json.dumps([e, events])
    # 失败后会话还能继续
    assert (await ask(alice, c, "你好"))["status"] == "COMPLETED"


@pytest.mark.parametrize("rt", RUNTIMES)
async def test_cancel_really_stops(plat, worker, alice, rt):
    a = await plat.published(rt)
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, "slow")
    await wait_event(eid, "text_delta")
    if rt == "claude":
        assert claude_children(), "运行中应该有 Claude 子进程"
    r = await alice.post(f"/executions/{eid}/cancel")
    assert r["cancel_requested"] and r["status"] == "RUNNING", "请求取消时不能直接说已取消"
    e = await wait_done(alice, eid, 20)
    assert e["status"] == "CANCELLED" and e["terminated_at"] and e["cancel_requested_at"], e
    if rt == "claude":
        assert not claude_children(), "取消后子进程必须已退出"
    await alice.post(f"/executions/{eid}/cancel", expect=409)
    calls = await alice.get(f"/executions/{eid}/model-calls")
    assert [x["status"] for x in calls] == ["cancelled"]


@pytest.mark.parametrize("rt", RUNTIMES)
async def test_rerun(plat, worker, alice, rt, db):
    a = await plat.published(rt)
    c = await start(alice, a["id"], plat.team_a)
    await ask(alice, c, "一")
    await ask(alice, c, "二")
    e = await wait_done(alice, (await alice.post(f"/conversations/{c}/rerun"))["id"])
    assert "第 2 轮：二" in e["result"], "重新执行不能把旧回答算进上下文"
    assert len(await alice.get(f"/conversations/{c}/messages")) == 4
    assert len(list(await db.scalars(select(Message)))) == 5, "旧回答仍保留在数据库"


async def test_claude_prompt_is_verbatim(plat, worker, alice, fake_llm):
    a = await plat.published("claude")
    c = await start(alice, a["id"], plat.team_a)
    e = await ask(alice, c, "@/etc/hosts 你好")
    assert "@/etc/hosts 你好" in e["result"] and "localhost" not in e["result"]


def test_claude_env_has_no_platform_secrets(tmp_path):
    from types import SimpleNamespace

    req = SimpleNamespace(model=SimpleNamespace(api_key="k", base_url="https://api.anthropic.com"))
    env = build_env(req, tmp_path)
    for k in os.environ:
        if k.startswith("AAP_"):
            assert env[k] == "", k
    assert env["ANTHROPIC_API_KEY"] == "k" and env["HOME"] == str(tmp_path)


async def test_approval_flow(plat, worker, alice, as_user):
    await plat.admin.patch(f"/tools/{plat.tools['add']}", {"permission_policy": "confirm"})
    for rt in RUNTIMES:
        a = await plat.published(rt, ["add"])
        c = await start(alice, a["id"], plat.team_a)
        for decision, final in (("approve", "SUCCESS"), ("reject", "REJECTED")):
            eid = await send(alice, c, "add 1 2")
            await wait_status(alice, eid, "WAITING_APPROVAL")
            t = (await alice.get(f"/executions/{eid}/tool-calls"))[0]
            assert t["status"] == "PENDING_APPROVAL"
            url = f"/executions/{eid}/tool-calls/{t['id']}/decision"
            await plat.admin.post(url, {"decision": "approve"}, expect=404)  # 别人不能代为确认
            await alice.post(url, {"decision": decision})
            assert (await wait_done(alice, eid))["status"] == "COMPLETED"
            assert (await alice.get(f"/executions/{eid}/tool-calls"))[0]["status"] == final


async def test_approval_timeout_and_cancel_while_waiting(plat, worker, alice):
    a = await plat.published("generic", ["add"], permission_policy="confirm_all")
    c = await start(alice, a["id"], plat.team_a)
    eid = await send(alice, c, "add 1 2")
    await wait_status(alice, eid, "WAITING_APPROVAL")
    assert (await wait_done(alice, eid))["status"] == "COMPLETED"
    assert (await alice.get(f"/executions/{eid}/tool-calls"))[0]["error_message"] == "用户没有同意执行这个工具"
    eid = await send(alice, c, "add 1 2")
    await wait_status(alice, eid, "WAITING_APPROVAL")
    await alice.post(f"/executions/{eid}/cancel")
    assert (await wait_done(alice, eid))["status"] == "CANCELLED"


async def test_max_turns(plat, worker, alice):
    a = await plat.published("generic", ["add"], max_turns=1)
    c = await start(alice, a["id"], plat.team_a)
    e = await ask(alice, c, "add 1 2")
    assert e["status"] == "FAILED" and e["error_code"] == "MAX_TURNS"


async def test_skill_and_no_tools_policy(plat, worker, alice, fake_llm):
    a = await plat.published("generic", ["add"], permission_policy="no_tools")
    c = await start(alice, a["id"], plat.team_a)
    assert "没有可用" in (await ask(alice, c, "add 1 2"))["result"]
    assert fake_llm.app.state.last_tools == []


async def test_concurrent_conversations(plat, worker, alice):
    a = await plat.published("generic")
    convs = [await start(alice, a["id"], plat.team_a) for _ in range(6)]
    rs = await asyncio.gather(*(ask(alice, c, f"问题{i}") for i, c in enumerate(convs)))
    assert all(f"第 1 轮：问题{i}" in r["result"] for i, r in enumerate(rs))
