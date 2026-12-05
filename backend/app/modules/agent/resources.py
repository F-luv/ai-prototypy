"""Agent 工作台的资源选择器：模型、工具、Skill 现在能不能给这个 Agent 用；不能用时说清原因和怎么办。只读。

权限（AR-301）：
- 先确认调用者能管理目标 Agent 或目标团队。已有的 Agent 用服务端记录的归属团队和共享团队，
  不信任传进来的 team_id；传进来的共享团队只保留调用者有权共享的（和保存时的规则一样）。
- 模型、工具、Skill 各按自己的管理权限决定能看到多少：管理员和对应资源的管理者看全部；
  普通开发者只看到授权给自己所在团队的（暂时不能给这个 Agent 用的会注明原因），以及这个 Agent 已经绑定的
  （说明为什么失效）。完全看不到的资源，不给名字、说明、数量，也不给别的团队的信息。
- 凭据只说有没有、能不能用，接口地址只给能管理模型的人。
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Concealed
from app.modules.agent import checks, public
from app.modules.agent import service as agents
from app.modules.agent.models import AgentModelBinding, AgentToolBinding
from app.modules.capability import service as capability
from app.modules.model import public as models
from app.modules.organization import public as organization
from app.modules.permission.context import AccessContext
from app.modules.skill import service as skills
from app.modules.skill.models import AgentSkillBinding

RUNTIMES = {"claude": "Claude Runtime", "generic": "Generic Runtime"}


def _problem(code: str, message: str, hint: str = "") -> dict[str, str]:
    return {"code": code, "message": message, "hint": hint}


async def options(
    db: AsyncSession,
    ctx: AccessContext,
    *,
    agent_id: uuid.UUID | None,
    team_id: uuid.UUID | None,
    runtime_type: str | None,
    share_team_ids: list[uuid.UUID] | None,
) -> dict[str, Any]:
    route, tools, skill_ids, saved = None, set(), set(), set()
    if agent_id is not None:
        a = await agents.get_managed(db, ctx, agent_id)
        team = a.team_id
        route = await db.scalar(select(AgentModelBinding.model_route_id).where(AgentModelBinding.agent_id == a.id))
        tools = set(await db.scalars(select(AgentToolBinding.tool_id).where(AgentToolBinding.agent_id == a.id)))
        skill_ids = set(await db.scalars(select(AgentSkillBinding.skill_id).where(AgentSkillBinding.agent_id == a.id)))
        saved = await checks.shared_teams(db, a.id)
        runtime_type = runtime_type or a.runtime_type
    else:
        ctx.require("agent:manage")
        if team_id is None:
            raise BadRequest("请选择归属团队")
        if not public.manages(ctx, team_id):
            raise Concealed("资源不存在")
        team = team_id
    if share_team_ids is None:
        shares = saved
    else:
        proposed = set(share_team_ids) - {team}
        # 和保存时一样：管理员能共享给任意团队；开发者只能共享给自己所在的团队（已经共享的保留）
        shares = proposed if ctx.is_admin else proposed & (ctx.team_ids | saved)
        shares &= set(await organization.team_names(db, shares))
    team_name = (await organization.team_names(db, [team])).get(team, "")

    see_models = ctx.is_admin or ctx.has("model:manage")
    routes = []
    for o in await models.route_options(db, None if see_models else set(ctx.team_ids), {route} if route else set()):
        h, errors, warnings = o.health, [], []
        if not h.enabled:
            errors.append(
                _problem("MODEL_DISABLED", "模型已停用（路由、模型或供应商）", "请模型管理员启用，或者换一个模型")
            )
        if runtime_type and h.runtime_type != runtime_type:
            errors.append(_problem("RUNTIME_MISMATCH", f"这个模型要用 {RUNTIMES.get(h.runtime_type, h.runtime_type)}",
                                   "换运行时，或者选别的模型"))  # fmt: skip
        if await models.missing_grants(db, h.deployment_id, {team}):
            errors.append(_problem("MODEL_NOT_GRANTED", f"没授权给归属团队“{team_name}”", "请模型管理员授权给这个团队"))
        if missing := await models.missing_grants(db, h.deployment_id, shares):
            who = await checks.team_list(db, ctx, missing)
            errors.append(_problem("MODEL_NOT_GRANTED_SHARED", f"共享团队没有授权：{who}",
                                   "请模型管理员授权，或者不共享给这些团队"))  # fmt: skip
        if h.key == "broken":
            errors.append(_problem("MODEL_KEY_BROKEN", "已保存的 API Key 解不开", "请模型管理员重新填写"))
        elif h.key == "missing":
            warnings.append(_problem("MODEL_NO_CREDENTIAL", "还没有配置 API Key：能保存、能发布，但不能调试和启用",
                                     "请模型管理员配置 API Key"))  # fmt: skip
        if h.test_state in ("untested", "stale", "failed"):
            text = {"untested": "还没测试过连接", "stale": "配置改过，还没重新测试", "failed": "最近一次测试连接失败"}
            warnings.append(_problem("MODEL_TEST", text[h.test_state], "可以请模型管理员测试连接"))
        verified = h.verified.get("tools")
        tool_calls = "verified" if verified else "failed" if verified is False else (
            "declared" if "tools" in h.declared else "missing")  # fmt: skip
        support = models.params.support(o.api_protocol, o.model_type, o.max_output_tokens)
        routes.append(
            {
                "id": str(o.route_id), "code": o.code, "name": o.name, "is_default": o.is_default,
                "deployment_id": str(h.deployment_id), "deployment_name": o.deployment_name,
                "model_name": o.model_name, "provider_name": o.provider_name, "runtime_type": h.runtime_type,
                "usable": not errors, "errors": errors, "warnings": warnings, "key": h.key,
                "test_state": h.test_state, "tool_calls": tool_calls, "params": support.out(),
                "bound": o.route_id == route, **({"base_url": o.base_url} if see_models else {}),
            }
        )  # fmt: skip

    see_tools = ctx.is_admin or ctx.has("mcp:manage")
    tool_items = await capability.overview(db, team, None if see_tools else set(ctx.team_ids), tools)
    for t in tool_items:
        t["bound"] = uuid.UUID(t["id"]) in tools
    for gone in tools - {uuid.UUID(t["id"]) for t in tool_items}:
        tool_items.append({"id": str(gone), "server_name": "", "tool_name": "已删除的工具", "description": "",
                           "permission_policy": "", "usable": False, "reason": "已删除", "bound": True})  # fmt: skip

    see_skills = ctx.is_admin or ctx.has("skill:manage")
    skill_items = await skills.overview(db, team, None if see_skills else set(ctx.team_ids), skill_ids)
    for s in skill_items:
        s["bound"] = uuid.UUID(s["id"]) in skill_ids
    for gone in skill_ids - {uuid.UUID(s["id"]) for s in skill_items}:
        skill_items.append({"id": str(gone), "name": "已删除的 Skill", "description": "", "usable": False,
                            "reason": "已删除", "bound": True})  # fmt: skip

    return {
        "team": {"id": str(team), "name": team_name},
        "runtime_type": runtime_type,
        "share_team_ids": sorted(map(str, shares)),
        "routes": routes,
        "tools": tool_items,
        "skills": skill_items,
        # 只有能管理模型的人才能在工作台里明确地新建路由，不会自动建
        "can_create_route": see_models,
    }
