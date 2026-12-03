"""当前用户和他的权限。每个请求都从数据库重新读取，改权限立即生效。"""

import uuid
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Concealed, Forbidden
from app.modules.identity.public import Account
from app.modules.organization import public as organization
from app.modules.permission import public as permission


@dataclass
class AccessContext:
    user: Account
    permissions: set[str] = field(default_factory=set)
    # 只包含：本人现在是成员、且没有停用的团队
    team_roles: dict[uuid.UUID, str] = field(default_factory=dict)
    ip: str | None = None

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    @property
    def is_admin(self) -> bool:
        return permission.ADMIN in self.permissions

    @property
    def team_ids(self) -> set[uuid.UUID]:
        return set(self.team_roles)

    @property
    def lead_team_ids(self) -> set[uuid.UUID]:
        return {t for t, r in self.team_roles.items() if r == "lead"}

    def has(self, code: str) -> bool:
        return code in self.permissions

    def require(self, *codes: str) -> None:
        missing = [c for c in codes if c not in self.permissions]
        if missing:
            raise Forbidden("没有权限执行此操作", details={"missing": missing})

    def require_team(self, team_id: uuid.UUID) -> None:
        if not self.is_admin and team_id not in self.team_roles:
            raise Concealed("资源不存在")

    def require_can_delegate(self, codes: set[str]) -> None:
        """不能把自己没有的权限给别人，也不能管理权限比自己高的账号。"""
        if not codes <= self.permissions:
            raise Forbidden("不能授予或管理超出自己权限范围的角色")


async def load_context(db: AsyncSession, user: Account, ip: str | None = None) -> AccessContext:
    teams = {m.team_id: m.member_role for m in await organization.memberships(db, user.id)}
    return AccessContext(user, await permission.permissions_of(db, user.id), teams, ip)
