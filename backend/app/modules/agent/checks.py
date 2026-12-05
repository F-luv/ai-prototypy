"""发布、调试、启用前的统一检查。规则只写在这里，各处只是检查对象不同：

  发布   当前草稿及其关联的全部资源
  调试   当前草稿（要真的调用模型，所以必须有密钥）
  启用   当前线上版本（草稿有问题不影响它）
  执行   任务绑定的那个版本，在 Worker 开跑前检查，见 execution/executor.py

保存草稿时的检查在 service._save_bindings，比这里宽：能保存不等于能发布。
错误会挡住操作，提醒只给人看。消息里只出现这个 Agent 自己的资源名，不出现地址和密钥。
团队名只说出查看的人自己所在的团队（管理员都能看），别的团队只说“你不在的其他团队”，不给名字和数量。
"""

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest
from app.modules.agent import variables, versions
from app.modules.agent.models import (
    AgentDefinition,
    AgentGrant,
    AgentModelBinding,
    AgentToolBinding,
    AgentVersion,
    AgentVersionModel,
)
from app.modules.capability import service as capability
from app.modules.model import public as models
from app.modules.organization import public as organization
from app.modules.permission.context import AccessContext
from app.modules.skill import service as skills
from app.modules.skill.models import AgentSkillBinding, SkillDefinition


@dataclass
class Report:
    errors: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)

    def error(self, code: str, message: str) -> None:
        self.errors.append({"code": code, "message": message})

    def warn(self, code: str, message: str) -> None:
        self.warnings.append({"code": code, "message": message})

    @property
    def ok(self) -> bool:
        return not self.errors

    def out(self) -> dict:
        return {"ok": self.ok, "errors": self.errors, "warnings": self.warnings}

    def raise_if_failed(self, action: str) -> None:
        if self.errors:
            text = "；".join(e["message"] for e in self.errors)
            raise BadRequest(f"不能{action}：{text}", code="AGENT_CHECK_FAILED", details=self.out())


@dataclass(frozen=True)
class Target:
    """要检查的配置。草稿和版本都转成这个样子。"""

    team_id: uuid.UUID
    runtime_type: str
    route_id: uuid.UUID | None
    tool_ids: frozenset[uuid.UUID]
    skill_ids: frozenset[uuid.UUID]
    permission_policy: str
    # 已发布版本：锁定的模型和指纹。草稿为 None，看路由
    pin: AgentVersionModel | None = None
    # Agent 级模型参数（只含设置了的）
    model_params: tuple[tuple[str, object], ...] = ()


async def team_list(db: AsyncSession, viewer: AccessContext, team_ids: set[uuid.UUID]) -> str:
    """把团队列成一句话，只说出查看的人看得到的团队名。"""
    seen = team_ids if viewer.is_admin else team_ids & viewer.team_ids
    names = sorted((await organization.team_names(db, seen)).values())
    if len(seen) < len(team_ids):
        names.append("你不在的其他团队")
    return "、".join(names)


async def shared_teams(db: AsyncSession, agent_id: uuid.UUID) -> set[uuid.UUID]:
    return set(await db.scalars(select(AgentGrant.team_id).where(AgentGrant.agent_id == agent_id)))


async def draft_target(db: AsyncSession, a: AgentDefinition) -> Target:
    def ids(col, where):
        return db.scalars(select(col).where(where))

    route = await db.scalar(select(AgentModelBinding.model_route_id).where(AgentModelBinding.agent_id == a.id))
    tools = frozenset(await ids(AgentToolBinding.tool_id, AgentToolBinding.agent_id == a.id))
    skill_ids = frozenset(await ids(AgentSkillBinding.skill_id, AgentSkillBinding.agent_id == a.id))
    params = tuple(sorted((a.model_params or {}).items()))
    return Target(a.team_id, a.runtime_type, route, tools, skill_ids, a.permission_policy, model_params=params)


def version_target(a: AgentDefinition, v: AgentVersion, pin: AgentVersionModel | None) -> Target:
    return Target(
        a.team_id,
        v.runtime_type,
        v.model_route_id,
        frozenset(uuid.UUID(t["tool_id"]) for t in v.tools),
        frozenset(uuid.UUID(s["skill_id"]) for s in v.skills),
        v.permission_policy,
        pin,
        tuple(sorted((v.model_params or {}).items())),
    )


async def inspect(db: AsyncSession, viewer: AccessContext, a: AgentDefinition, t: Target, *, need_key: bool) -> Report:
    """need_key：启用、调试、给启用中的 Agent 发布，都要真的调用模型，没密钥算错误；其他发布只算提醒。"""
    r = Report()
    if not await organization.is_active_team(db, a.team_id):
        r.error("TEAM_DISABLED", "归属团队已停用")
    if t.pin is not None:
        # 已发布版本：看锁定的模型本身，路由停用不影响
        if t.pin.state != "pinned":
            r.error("MODEL_UNRESOLVABLE", "这个版本查不到锁定的模型，不能执行，请重新发布")
            return r
        await models.lock_deployment(db, t.pin.deployment_id)
        m = await models.pinned_health(db, t.pin.deployment_id)
        if not m.enabled:
            r.error("MODEL_DISABLED", "锁定的模型或它的供应商已停用")
        if m.fingerprint != t.pin.fingerprint:
            r.error("MODEL_CHANGED", "模型配置在发布后改过，这个版本不能再运行，请重新发布")
    elif t.route_id is None:
        r.error("NO_MODEL", "还没有绑定模型")
        return r
    else:
        await models.lock_route(db, t.route_id)
        m = await models.route_health(db, t.route_id)
        if not m.enabled:
            r.error("MODEL_DISABLED", "绑定的模型已停用（路由、模型或供应商）")
    if m.runtime_type != t.runtime_type:
        r.error("RUNTIME_MISMATCH", "运行时与模型不匹配：Claude 模型用 Claude Runtime，其他模型用 Generic Runtime")
    teams = {t.team_id} | await shared_teams(db, a.id)
    if missing := await models.missing_grants(db, m.deployment_id, teams):
        r.error("MODEL_NOT_GRANTED", f"这些团队没有模型授权：{await team_list(db, viewer, missing)}")
    _check_key(r, m, need_key)
    _check_capabilities(r, m, t)
    await _check_params(db, r, t)
    if bad := await capability.unusable(db, t.team_id, set(t.tool_ids)):
        names = await capability.names(db, bad)
        listed = "、".join(sorted(names.values())) or f"{len(bad)} 个已删除的工具"
        r.error("TOOL_UNUSABLE", f"这些工具没启用、不可用或没授权给归属团队：{listed}")
    if bad := await skills.unusable(db, t.team_id, set(t.skill_ids)):
        rows = await db.scalars(select(SkillDefinition.name).where(SkillDefinition.id.in_(bad)))
        listed = "、".join(sorted(rows)) or f"{len(bad)} 个已删除的 Skill"
        r.error("SKILL_UNUSABLE", f"这些 Skill 没启用或没授权给归属团队：{listed}")
    return r


def _check_key(r: Report, m: models.RouteHealth, need_key: bool) -> None:
    if m.key == "broken":
        r.error("MODEL_KEY_BROKEN", "已保存的 API Key 解不开，请到模型中心重新填写")
    elif m.key == "missing":
        if need_key:
            r.error("MODEL_NO_CREDENTIAL", "模型还没有配置 API Key")
        else:
            r.warn("MODEL_NO_CREDENTIAL", "模型还没有配置 API Key，发布后不能启用")
    # 测试结果只做提醒：密钥是不是真的有效，以实际调用为准
    hint = {
        "untested": "模型还没测试过连接",
        "stale": "模型配置改过，还没重新测试",
        "failed": "模型最近一次测试连接失败",
    }
    if m.test_state in hint:
        r.warn("MODEL_TEST", hint[m.test_state])


async def _check_params(db: AsyncSession, r: Report, t: Target) -> None:
    """Agent 级参数：已发布版本按锁定的模型配置查，草稿按路由现在指向的模型查。"""
    params = dict(t.model_params)
    if not params:
        return
    if t.pin is not None:
        support = models.params.support_of_config(t.pin.config)
    else:
        support = await models.route_param_support(db, t.route_id)
    errors, warnings = models.params.problems(support, params)
    for code, message in errors:
        r.error(code, message)
    for code, message in warnings:
        r.warn(code, message)


def _check_capabilities(r: Report, m: models.RouteHealth, t: Target) -> None:
    if not t.tool_ids:
        return
    if t.permission_policy == "no_tools":
        r.warn("TOOLS_UNUSED", "绑定了工具，但权限策略是“不使用工具”，这些工具不会被调用")
        return
    # 和发消息、Worker 开跑前用同一条规则：没声明不行；测试说不支持，声明了也不行
    need = versions.required_capabilities(t.tool_ids, t.permission_policy)
    if problem := models.missing_capability(m.declared, m.verified, need):
        r.error(problem[0], f"绑定了工具，但{problem[1]}")


async def check_draft(db: AsyncSession, viewer: AccessContext, a: AgentDefinition, *, need_key: bool) -> Report:
    r = await inspect(db, viewer, a, await draft_target(db, a), need_key=need_key)
    if names := variables.unused(list(a.variables or []), a.system_prompt):
        r.warn("VARIABLE_UNUSED", f"定义了但系统提示词里没用到的变量：{'、'.join(names)}")
    return r


async def check_current(db: AsyncSession, viewer: AccessContext, a: AgentDefinition) -> Report | None:
    if not a.current_version_id:
        return None
    v = await db.get(AgentVersion, a.current_version_id)
    return await inspect(db, viewer, a, version_target(a, v, await versions.pin_of(db, v.id)), need_key=True)
