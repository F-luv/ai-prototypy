import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.db.query import like, paginate
from app.modules.audit import service as audit
from app.modules.identity import public as identity
from app.modules.organization import policy
from app.modules.organization.models import Organization, Team, TeamMember
from app.modules.organization.schemas import MemberIn, MemberOut, OrgUpdate, TeamCreate, TeamOut, TeamUpdate
from app.modules.permission.context import AccessContext


async def get_org(db: AsyncSession) -> Organization:
    org = await db.scalar(select(Organization).order_by(Organization.created_at).limit(1))
    if not org:
        raise NotFound("组织尚未初始化")
    return org


async def update_org(db: AsyncSession, ctx: AccessContext, data: OrgUpdate) -> Organization:
    org = await get_org(db)
    org.name, org.description, org.updated_by = data.name, data.description, ctx.user_id
    audit.record(db, ctx, "org.update", "organization", org.id)
    await db.commit()
    return org


async def get_team(db: AsyncSession, team_id: uuid.UUID) -> Team:
    team = await db.get(Team, team_id)
    if not team:
        raise NotFound("团队不存在")
    return team


async def list_options(db: AsyncSession, ctx: AccessContext) -> list[Team]:
    stmt = select(Team).where(Team.status == "active").order_by(Team.name)
    if not any(ctx.has(p) for p in ("system:admin", "team:manage", "mcp:manage", "skill:manage")):
        stmt = stmt.where(Team.id.in_(ctx.team_ids))
    return list(await db.scalars(stmt))


async def list_teams(db: AsyncSession, ctx: AccessContext, page: int, size: int, keyword: str):
    policy.require_team_list(ctx)
    stmt = select(Team).order_by(Team.name)
    if not policy.manages_all(ctx):
        stmt = stmt.where(Team.id.in_(ctx.lead_team_ids))
    if keyword:
        stmt = stmt.where(Team.name.ilike(like(keyword)) | Team.code.ilike(like(keyword)))
    teams, total = await paginate(db, stmt, page, size)
    counts = dict(
        (
            await db.execute(
                select(TeamMember.team_id, func.count())
                .where(TeamMember.team_id.in_([t.id for t in teams]))
                .group_by(TeamMember.team_id)
            )
        ).all()
    )
    return [TeamOut.model_validate(t).model_copy(update={"member_count": counts.get(t.id, 0)}) for t in teams], total


async def create_team(db: AsyncSession, ctx: AccessContext, data: TeamCreate) -> Team:
    if await db.scalar(select(Team.id).where(Team.code == data.code)):
        raise Conflict("团队编码已存在")
    team = Team(organization_id=(await get_org(db)).id, created_by=ctx.user_id, **data.model_dump())
    db.add(team)
    await db.flush()
    audit.record(db, ctx, "team.create", "team", team.id, code=data.code)
    await db.commit()
    return team


async def update_team(db: AsyncSession, ctx: AccessContext, team_id: uuid.UUID, data: TeamUpdate) -> Team:
    team = await get_team(db, team_id)
    for k, v in data.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(team, k, v)
    team.updated_by = ctx.user_id
    audit.record(db, ctx, "team.update", "team", team_id, fields=sorted(data.model_fields_set))
    await db.commit()
    return team


async def list_members(db: AsyncSession, ctx: AccessContext, team_id: uuid.UUID) -> list[MemberOut]:
    policy.require_manage_members(ctx, team_id)
    await get_team(db, team_id)
    rows = list(await db.scalars(select(TeamMember).where(TeamMember.team_id == team_id)))
    people = await identity.accounts(db, [r.user_id for r in rows])
    out = [
        MemberOut(
            user_id=r.user_id,
            username=people[r.user_id].username,
            display_name=people[r.user_id].display_name,
            member_role=r.member_role,
        )
        for r in rows
    ]
    return sorted(out, key=lambda m: m.username)


async def _member(db: AsyncSession, team_id: uuid.UUID, user_id: uuid.UUID) -> TeamMember | None:
    # 锁住这一行，避免检查之后身份被别人改掉
    stmt = select(TeamMember).where(TeamMember.team_id == team_id, TeamMember.user_id == user_id)
    return await db.scalar(stmt.with_for_update())


async def put_member(db: AsyncSession, ctx: AccessContext, team_id: uuid.UUID, data: MemberIn) -> None:
    policy.require_manage_members(ctx, team_id)
    await get_team(db, team_id)
    member = await _member(db, team_id, data.user_id)
    policy.require_put_member(ctx, team_id, data.user_id, data.member_role, member.member_role if member else None)
    account = await identity.get_account(db, data.user_id)
    if not account or not account.is_active:
        raise NotFound("用户不存在或已停用")
    if member:
        member.member_role = data.member_role
    else:
        db.add(TeamMember(team_id=team_id, user_id=data.user_id, member_role=data.member_role))
        await identity.mark_joined_team(db, data.user_id)
    audit.record(db, ctx, "team.put_member", "team", team_id, user=str(data.user_id), role=data.member_role)
    await db.commit()


async def remove_member(db: AsyncSession, ctx: AccessContext, team_id: uuid.UUID, user_id: uuid.UUID) -> None:
    policy.require_manage_members(ctx, team_id)
    member = await _member(db, team_id, user_id)
    if not member:
        raise NotFound("成员不存在")
    policy.require_remove_member(ctx, team_id, member.member_role)
    await db.delete(member)
    audit.record(db, ctx, "team.remove_member", "team", team_id, user=str(user_id))
    await db.commit()
