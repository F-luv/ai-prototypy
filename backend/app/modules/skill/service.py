import uuid

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from app.core.errors import BadRequest, Conflict, NotFound
from app.db.query import like, paginate
from app.modules.audit import service as audit
from app.modules.organization import public as organization
from app.modules.permission.context import AccessContext
from app.modules.skill.models import SkillDefinition, SkillGrant, SkillVersion
from app.modules.skill.schemas import SkillIn, SkillOption, SkillOut, SkillUpdate


def usable_by(team_id: uuid.UUID) -> ColumnElement[bool]:
    granted = select(SkillGrant.skill_id).where(SkillGrant.team_id == team_id)
    return (SkillDefinition.status == "enabled") & or_(
        SkillDefinition.scope == "global", SkillDefinition.id.in_(granted)
    )


async def latest_version(db: AsyncSession, skill_id: uuid.UUID) -> SkillVersion:
    stmt = select(SkillVersion).where(SkillVersion.skill_id == skill_id).order_by(SkillVersion.version_no.desc())
    v = await db.scalar(stmt.limit(1))
    if not v:
        raise NotFound("Skill 没有版本")
    return v


async def to_out(db: AsyncSession, s: SkillDefinition) -> SkillOut:
    v = await latest_version(db, s.id)
    teams = list(await db.scalars(select(SkillGrant.team_id).where(SkillGrant.skill_id == s.id)))
    return SkillOut.model_validate(s).model_copy(
        update={"team_ids": teams, "version_no": v.version_no, "instructions": v.instructions}
    )


async def list_skills(db: AsyncSession, page: int, size: int, keyword: str):
    stmt = select(SkillDefinition).order_by(SkillDefinition.created_at.desc())
    if keyword:
        stmt = stmt.where(SkillDefinition.name.ilike(like(keyword)) | SkillDefinition.code.ilike(like(keyword)))
    rows, total = await paginate(db, stmt, page, size)
    return [await to_out(db, r) for r in rows], total


async def _set_teams(db: AsyncSession, skill_id: uuid.UUID, ids: list[uuid.UUID]) -> None:
    wanted = set(ids)
    await organization.require_teams_exist(db, wanted)
    await db.execute(delete(SkillGrant).where(SkillGrant.skill_id == skill_id))
    db.add_all([SkillGrant(skill_id=skill_id, team_id=i) for i in wanted])


async def create_skill(db: AsyncSession, ctx: AccessContext, data: SkillIn) -> SkillOut:
    if await db.scalar(select(SkillDefinition.id).where(SkillDefinition.code == data.code)):
        raise Conflict("Skill 编码已存在")
    s = SkillDefinition(**data.model_dump(exclude={"team_ids", "instructions"}), created_by=ctx.user_id)
    db.add(s)
    await db.flush()
    db.add(SkillVersion(skill_id=s.id, version_no=1, instructions=data.instructions, created_by=ctx.user_id))
    await _set_teams(db, s.id, data.team_ids)
    audit.record(db, ctx, "skill.create", "skill", s.id, code=s.code)
    await db.commit()
    return await to_out(db, s)


async def update_skill(db: AsyncSession, ctx: AccessContext, skill_id: uuid.UUID, data: SkillUpdate) -> SkillOut:
    s = await db.get(SkillDefinition, skill_id)
    if not s:
        raise NotFound("Skill 不存在")
    changes = data.model_dump(exclude_unset=True)
    teams, text = changes.pop("team_ids", None), changes.pop("instructions", None)
    for k, v in changes.items():
        if v is not None:
            setattr(s, k, v)
    if teams is not None:
        await _set_teams(db, s.id, teams)
    if text is not None:
        cur = await latest_version(db, s.id)
        if text != cur.instructions:
            db.add(
                SkillVersion(skill_id=s.id, version_no=cur.version_no + 1, instructions=text, created_by=ctx.user_id)
            )
    s.updated_by = ctx.user_id
    audit.record(db, ctx, "skill.update", "skill", s.id, fields=sorted(data.model_fields_set))
    await db.commit()
    return await to_out(db, s)


async def delete_skill(db: AsyncSession, ctx: AccessContext, skill_id: uuid.UUID) -> None:
    s = await db.get(SkillDefinition, skill_id)
    if not s:
        raise NotFound("Skill 不存在")
    await db.delete(s)
    audit.record(db, ctx, "skill.delete", "skill", skill_id, code=s.code)
    await db.commit()


async def options_for_team(db: AsyncSession, team_id: uuid.UUID) -> list[SkillOption]:
    rows = await db.scalars(select(SkillDefinition).where(usable_by(team_id)).order_by(SkillDefinition.name))
    return [SkillOption.model_validate(r) for r in rows]


async def ensure_usable(db: AsyncSession, team_id: uuid.UUID, ids: set[uuid.UUID]) -> None:
    if not ids:
        return
    ok = set(await db.scalars(select(SkillDefinition.id).where(SkillDefinition.id.in_(ids), usable_by(team_id))))
    if ids - ok:
        raise BadRequest("包含未启用或未授权给该团队的 Skill")
