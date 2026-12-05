"""版本治理：锁定模型的记录、版本详情、比较、恢复。

“有效配置”指真正影响 Agent 行为的东西：提示词、最大轮数、权限策略、运行时、绑定的工具和它们的说明与参数格式、
Skill 和它的版本、模型（草稿看路由现在指向的模型和它的行为指纹，版本看锁定的模型）、Agent 级模型参数、
输入变量定义、开场白。后三项旧版本是空的，和没设置的草稿一样，不会凭空出现“有未发布的修改”。
比较、“有没有未发布的修改”、恢复预览都按有效配置算，所以路由换了模型、草稿文字没变，也算有改动，可以重新发布。
"""

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.modules.agent.models import (
    AgentDefinition,
    AgentModelBinding,
    AgentToolBinding,
    AgentVersion,
    AgentVersionModel,
)
from app.modules.capability import service as capability
from app.modules.capability.models import ToolDefinition
from app.modules.mcp.models import McpServer
from app.modules.model import public as models
from app.modules.permission.context import AccessContext
from app.modules.skill import service as skills
from app.modules.skill.models import AgentSkillBinding, SkillDefinition

LABELS = {
    "runtime_type": "运行时",
    "system_prompt": "系统提示词",
    "max_turns": "最大轮数",
    "permission_policy": "工具权限策略",
    "tools": "工具",
    "skills": "Skill",
    "model": "模型",
    "model_params": "模型参数",
    "variables": "输入变量",
    "opening": "开场白",
}


def required_capabilities(tools: Any, permission_policy: str) -> set[str]:
    """这个版本运行时要模型具备的能力。绑了工具并且会用工具，就要支持工具调用。"""
    return {"tools"} if tools and permission_policy != "no_tools" else set()


def digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _tool_digest(description: str, schema: Any) -> str:
    return digest([description, schema])


# ---- 锁定记录 ----


async def pin_of(db: AsyncSession, version_id: uuid.UUID) -> AgentVersionModel | None:
    return await db.get(AgentVersionModel, version_id)


def record_pin(db: AsyncSession, version: AgentVersion, pin: models.Pin) -> None:
    """和版本在同一个事务里写入。数据库在提交时检查每个新版本都有这一行。"""
    db.add(
        AgentVersionModel(
            version_id=version.id,
            deployment_id=pin.deployment_id,
            route_id=pin.route_id,
            source="publish" if version.kind == "published" else "test",
            state="pinned",
            fp_version=pin.fp_version,
            fingerprint=pin.fingerprint,
            config=pin.config,
        )
    )


async def model_changed(db: AsyncSession, version_id: uuid.UUID) -> bool:
    """锁定的模型查不到，或者配置在锁定后改过：这个版本不能再运行。"""
    m = await pin_of(db, version_id)
    if m is None or m.state != "pinned":
        return True
    return (await models.pinned_health(db, m.deployment_id)).fingerprint != m.fingerprint


def can_see_urls(ctx: AccessContext) -> bool:
    return ctx.is_admin or ctx.has("model:manage")


async def model_out(db: AsyncSession, ctx: AccessContext, version_id: uuid.UUID) -> dict[str, Any] | None:
    """版本锁定的模型，给界面看。接口地址只给能管理模型的人。"""
    m = await pin_of(db, version_id)
    if m is None:
        return None
    out = {k: v for k, v in m.config.items() if k != "base_url" or can_see_urls(ctx)}
    out |= {
        "source": m.source,
        "state": m.state,
        "deployment_id": str(m.deployment_id) if m.deployment_id else None,
        "fingerprint": m.fingerprint,
        "fp_version": m.fp_version,
        "created_at": m.created_at.isoformat(),
        "changed": await model_changed(db, version_id),
    }
    return out


# ---- 有效配置 ----


async def _draft_tools(db: AsyncSession, agent_id: uuid.UUID) -> dict[str, dict]:
    stmt = (
        select(ToolDefinition, McpServer.code)
        .join(McpServer, McpServer.id == ToolDefinition.server_id)
        .join(AgentToolBinding, AgentToolBinding.tool_id == ToolDefinition.id)
        .where(AgentToolBinding.agent_id == agent_id)
    )
    return {
        str(t.id): {"name": f"{code}/{t.tool_name}", "digest": _tool_digest(t.description, t.input_schema)}
        for t, code in await db.execute(stmt)
    }


async def _draft_skills(db: AsyncSession, agent_id: uuid.UUID) -> dict[str, dict]:
    out = {}
    stmt = select(SkillDefinition).join(AgentSkillBinding, AgentSkillBinding.skill_id == SkillDefinition.id)
    for s in await db.scalars(stmt.where(AgentSkillBinding.agent_id == agent_id)):
        out[str(s.id)] = {"name": s.name, "version_no": (await skills.latest_version(db, s.id)).version_no}
    return out


async def draft_view(db: AsyncSession, a: AgentDefinition) -> dict[str, Any]:
    route = await db.scalar(select(AgentModelBinding.model_route_id).where(AgentModelBinding.agent_id == a.id))
    model = None
    if route:
        pin = await models.pin_route(db, route)
        model = {"deployment_id": str(pin.deployment_id), "name": pin.config["deployment_name"],
                 "model_name": pin.config["model_name"], "fingerprint": pin.fingerprint}  # fmt: skip
    return {
        "runtime_type": a.runtime_type,
        "system_prompt": a.system_prompt,
        "max_turns": a.max_turns,
        "permission_policy": a.permission_policy,
        "tools": await _draft_tools(db, a.id),
        "skills": await _draft_skills(db, a.id),
        "model": model,
        "model_params": dict(a.model_params or {}),
        "variables": list(a.variables or []),
        "opening": a.opening or "",
    }


async def version_view(db: AsyncSession, v: AgentVersion) -> dict[str, Any]:
    m = await pin_of(db, v.id)
    model = None
    if m is not None:
        model = {"deployment_id": str(m.deployment_id) if m.deployment_id else None,
                 "name": m.config.get("deployment_name", ""), "model_name": m.config.get("model_name", ""),
                 "fingerprint": m.fingerprint}  # fmt: skip
    return {
        "runtime_type": v.runtime_type,
        "system_prompt": v.system_prompt,
        "max_turns": v.max_turns,
        "permission_policy": v.permission_policy,
        "tools": {
            t["tool_id"]: {
                "name": f"{t['server_code']}/{t['tool_name']}",
                "digest": _tool_digest(t["description"], t["input_schema"]),
            }
            for t in v.tools
        },  # fmt: skip
        "skills": {s["skill_id"]: {"name": s["name"], "version_no": s["version_no"]} for s in v.skills},
        "model": model,
        "model_params": dict(v.model_params or {}),
        "variables": list(v.variables or []),
        "opening": v.opening or "",
    }


def _show(field: str, value: Any) -> Any:
    """给人看的样子。"""
    if field == "tools":
        return sorted(x["name"] for x in value.values())
    if field == "skills":
        return sorted(f"{x['name']} v{x['version_no']}" for x in value.values())
    if field == "model":
        return f"{value['name']}（{value['model_name']}）" if value and value.get("deployment_id") else "查不到模型"
    if field == "model_params":
        names = {"temperature": "Temperature", "max_output_tokens": "最大输出"}
        return "、".join(f"{names[k]} {v}" for k, v in sorted(value.items())) or "沿用模型的设置"
    if field == "variables":
        return [f"{d['label']}（{{{{{d['name']}}}}}）" for d in value]
    return value


def _behavior(field: str, value: Any) -> Any:
    """比较时只看影响行为的部分。模型按编号和行为指纹比（实际模型名、地址、协议、参数都在指纹里），
    模型和供应商的显示名不算。工具名会注册给模型、Skill 名会拼进系统提示词，所以照常比较。"""
    if field == "model" and value:
        return {"deployment_id": value.get("deployment_id"), "fingerprint": value.get("fingerprint")}
    return value


def compare(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    """两份有效配置有哪些不同。工具和模型连内容一起比：名字一样、说明或配置变了，也算不同。"""
    out = []
    for field, label in LABELS.items():
        if _behavior(field, old[field]) == _behavior(field, new[field]):
            continue
        item = {"field": field, "label": label, "before": _show(field, old[field]), "after": _show(field, new[field])}
        if item["before"] == item["after"]:
            item["note"] = "模型的行为配置变了" if field == "model" else "工具的说明或参数格式更新了"
        out.append(item)
    return out


async def view_of(db: AsyncSession, a: AgentDefinition, which: str) -> tuple[str, dict[str, Any]]:
    """which：draft、current，或者版本编号（uuid）。只能取这个 Agent 自己的已发布版本。"""
    if which == "draft":
        return "草稿", await draft_view(db, a)
    if which == "current":
        if not a.current_version_id:
            raise NotFound("还没有发布过")
        which = str(a.current_version_id)
    try:
        vid = uuid.UUID(which)
    except ValueError:
        raise NotFound("版本不存在") from None
    v = await db.get(AgentVersion, vid)
    if not v or v.agent_id != a.id or v.kind != "published":
        raise NotFound("版本不存在")
    return f"v{v.version_no}", await version_view(db, v)


# ---- 恢复 ----


def _item(kind: str, status: str, name: str, detail: str) -> dict[str, str]:
    return {"kind": kind, "status": status, "name": name, "detail": detail}


async def restore_plan(db: AsyncSession, ctx: AccessContext, a: AgentDefinition, v: AgentVersion) -> dict[str, Any]:
    """恢复会怎样。把缺失、失效、变化的依赖一项项列出来，不悄悄删，也不自动换模型。

    status：ok 原样恢复；changed 能恢复但内容变了；unusable 能恢复但发布时会被拦下；
    warn 能恢复也能发布，但要注意；missing 已删除，恢复不了，确认后跳过；kept 草稿保持现在的设置。
    blocked 不为空时不能恢复（原来的模型路由查不到：不换成别的模型冒充恢复，也不选默认模型）。

    加锁顺序：路由 → 模型 → 供应商 → 工具 → Skill，和发布一样。"""
    from app.modules.agent import checks  # checks 引用了本模块，放这里避免循环引用

    items: list[dict[str, Any]] = []
    # 预览摘要除了绑定给人看的清单，还绑定实际状态：清单文字一样（比如已经写着“变了”又改了一次）也能发现
    facts: list[Any] = []
    old = await version_view(db, v)

    # 模型：用版本当时的路由。路由删了就保持草稿现在的模型，不自动选默认模型
    route_ok = False
    try:
        await models.lock_route(db, v.model_route_id)
        pin = await models.pin_route(db, v.model_route_id)
        health = await models.route_health(db, v.model_route_id)
        route_ok = True
    except NotFound:
        items.append(_item("model", "missing", "原来的模型路由",
                           "查不到了，不能恢复。不会换成草稿现在的模型或默认模型来冒充恢复"))  # fmt: skip
    if route_ok:
        name = f"{pin.config['deployment_name']}（{pin.config['model_name']}）"
        was = old["model"]
        if was is None or was["deployment_id"] != str(pin.deployment_id):
            items.append(
                _item("model", "changed", name, f"路由现在指向别的模型。原来是 {_show('model', was)}，恢复后用 {name}")
            )
        elif was["fingerprint"] != pin.fingerprint:
            items.append(_item("model", "changed", name, "同一个模型，但配置在这个版本发布后改过"))
        else:
            items.append(_item("model", "ok", name, ""))
        facts.append(["model", str(pin.deployment_id), pin.fingerprint, health.enabled, pin.runtime_type])

    # 工具
    ids = {uuid.UUID(t) for t in old["tools"]}
    alive = await capability.names(db, ids, lock=True)
    bad = await capability.unusable(db, a.team_id, ids & set(alive))
    now = await _draft_tool_digests(db, ids & set(alive))
    facts.append(["tools", sorted(now.items()), sorted(map(str, bad))])
    for tid, t in sorted(old["tools"].items(), key=lambda x: x[1]["name"]):
        i = uuid.UUID(tid)
        if i not in alive:
            items.append(_item("tool", "missing", t["name"], "已删除，恢复不了"))
        elif i in bad:
            items.append(_item("tool", "unusable", t["name"], "没启用或没授权给归属团队，发布时会被拦下"))
        elif now.get(tid) != t["digest"]:
            items.append(_item("tool", "changed", t["name"], "说明或参数格式更新了"))
        else:
            items.append(_item("tool", "ok", t["name"], ""))

    # Skill：草稿只能绑 Skill 本身，发布时用最新版
    sids = {uuid.UUID(s) for s in old["skills"]}
    stmt = select(SkillDefinition).where(SkillDefinition.id.in_(sids)).with_for_update(read=True)
    rows = {s.id: s for s in await db.scalars(stmt)}
    bad = await skills.unusable(db, a.team_id, set(rows))
    facts.append(["skills", sorted(map(str, bad))])
    for sid, s in sorted(old["skills"].items(), key=lambda x: x[1]["name"]):
        i = uuid.UUID(sid)
        if i not in rows:
            items.append(_item("skill", "missing", s["name"], "已删除，恢复不了"))
            continue
        latest = (await skills.latest_version(db, i)).version_no
        facts.append([sid, latest])
        if i in bad:
            items.append(_item("skill", "unusable", s["name"], "没启用或没授权给归属团队，发布时会被拦下"))
        elif latest != s["version_no"]:
            items.append(
                _item(
                    "skill",
                    "changed",
                    s["name"],
                    f"这个版本用的是 v{s['version_no']}，Skill 已更新到 v{latest}，恢复后会用 v{latest}",
                )
            )
        else:
            items.append(_item("skill", "ok", s["name"], ""))

    if route_ok:
        # 恢复后的草稿用统一检查跑一遍：模型授权（归属团队和共享团队）、密钥能不能用、必需能力、运行时、团队状态。
        # 和发布用同一套规则；工具、Skill 的问题上面已经逐项列出。
        # 检查结论写进清单，跟着清单进摘要；只看结论（密钥有没有、能不能解开），不看密钥内容和测试新旧，
        # 所以正常换密钥不让预览过期
        after = checks.Target(a.team_id, v.runtime_type, v.model_route_id, frozenset(alive),
                              frozenset(rows), v.permission_policy,
                              model_params=tuple(sorted((v.model_params or {}).items())))  # fmt: skip
        report = await checks.inspect(db, ctx, a, after, need_key=a.status == "enabled")
        for e in report.errors:
            if e["code"] not in ("TOOL_UNUSABLE", "SKILL_UNUSABLE"):
                kind = "team" if e["code"] == "TEAM_DISABLED" else "model"
                if e["code"].startswith("AGENT_PARAM"):
                    kind = "params"
                items.append(_item(kind, "unusable", name, f"{e['message']}，发布时会被拦下"))
        for w in report.warnings:
            if w["code"] == "MODEL_NO_CREDENTIAL":
                items.append(_item("model", "warn", name, w["message"]))

    if old["model_params"] or old["variables"] or old["opening"]:
        items.append(_item("settings", "ok", "模型参数、输入变量、开场白", "按这个版本的内容恢复"))
    items.append(_item("grants", "kept", "共享团队", "版本里不记共享团队，保持草稿现在的设置"))
    return {
        "version_no": v.version_no,
        "revision": a.revision,
        "items": items,
        "digest": digest([a.revision, items, facts]),
        "blocked": None if route_ok else "原来的模型路由查不到了，不能恢复这个版本",
    }


async def _draft_tool_digests(db: AsyncSession, ids: set[uuid.UUID]) -> dict[str, str]:
    rows = await db.scalars(select(ToolDefinition).where(ToolDefinition.id.in_(ids)))
    return {str(t.id): _tool_digest(t.description, t.input_schema) for t in rows}
