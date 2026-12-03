"""谁能管理哪个团队的成员。所有检查都在这里，接口和网页不重复判断。"""

import uuid

from app.core.errors import Concealed, Forbidden
from app.modules.permission.context import AccessContext


def manages_all(ctx: AccessContext) -> bool:
    return ctx.is_admin or ctx.has("team:manage")


def require_team_list(ctx: AccessContext) -> None:
    if not manages_all(ctx) and not ctx.lead_team_ids:
        raise Forbidden("没有权限执行此操作", details={"missing": ["team:manage"]})


def require_manage_members(ctx: AccessContext, team_id: uuid.UUID) -> None:
    if manages_all(ctx) or team_id in ctx.lead_team_ids:
        return
    if team_id in ctx.team_roles:
        raise Forbidden("只有团队负责人能管理成员")
    raise Concealed("团队不存在")


def require_put_member(
    ctx: AccessContext, team_id: uuid.UUID, user_id: uuid.UUID, new_role: str, current_role: str | None
) -> None:
    require_manage_members(ctx, team_id)
    if ctx.is_admin:
        return
    if user_id == ctx.user_id:
        raise Forbidden("不能把自己加入团队，或修改自己的身份")
    if not manages_all(ctx) and "lead" in (new_role, current_role):
        raise Forbidden("负责人只能由团队管理员任命或调整")


def require_remove_member(ctx: AccessContext, team_id: uuid.UUID, current_role: str | None) -> None:
    require_manage_members(ctx, team_id)
    if not manages_all(ctx) and current_role == "lead":
        raise Forbidden("负责人只能由团队管理员任命或调整")
