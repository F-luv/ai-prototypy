"""organization 对其他模块开放的只读接口。其他模块不能直接使用 organization.models。

团队 ID 只是一个编号，不代表权限。判断能否访问，必须用这里的成员关系。
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest
from app.modules.organization.models import Team, TeamMember


@dataclass(frozen=True)
class Membership:
    team_id: uuid.UUID
    team_name: str
    member_role: str


async def memberships(db: AsyncSession, user_id: uuid.UUID) -> list[Membership]:
    """用户当前有效的团队。停用的团队不算。"""
    stmt = (
        select(Team.id, Team.name, TeamMember.member_role)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.user_id == user_id, Team.status == "active")
        .order_by(Team.name)
    )
    return [Membership(*r) for r in await db.execute(stmt)]


async def is_active_team(db: AsyncSession, team_id: uuid.UUID) -> bool:
    return await db.scalar(select(Team.id).where(Team.id == team_id, Team.status == "active")) is not None


async def is_active_member(db: AsyncSession, team_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    stmt = (
        select(TeamMember.id)
        .join(Team, Team.id == TeamMember.team_id)
        .where(TeamMember.team_id == team_id, TeamMember.user_id == user_id, Team.status == "active")
    )
    return await db.scalar(stmt) is not None


async def team_names(db: AsyncSession, team_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    return dict((await db.execute(select(Team.id, Team.name).where(Team.id.in_(set(team_ids))))).all())


async def require_teams_exist(db: AsyncSession, team_ids: Iterable[uuid.UUID]) -> None:
    wanted = set(team_ids)
    if wanted and len(await team_names(db, wanted)) != len(wanted):
        raise BadRequest("团队不存在")


async def require_active_team(db: AsyncSession, team_id: uuid.UUID) -> None:
    if not await is_active_team(db, team_id):
        raise BadRequest("团队不存在或已停用")
