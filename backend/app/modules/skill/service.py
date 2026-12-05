import uuid

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from app.core.errors import BadRequest, Conflict, NotFound
from app.db.query import like, paginate
from app.modules.agent import public as agents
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
    # 锁住 Skill：正在绑定或发布它的 Agent 做完以后才检查，检查完到删除之间也不会有人新绑上
    s = await db.scalar(select(SkillDefinition).where(SkillDefinition.id == skill_id).with_for_update())
    if not s:
        raise NotFound("Skill 不存在")
    if users := await agents.users_of(db, skill_ids={s.id}):
        raise agents.in_use(ctx, users, f"Skill {s.name}")
    await agents.forget_deleted(db, skill_ids={s.id})
    await db.delete(s)
    audit.record(db, ctx, "skill.delete", "skill", skill_id, code=s.code)
    await db.commit()


async def options_for_team(db: AsyncSession, team_id: uuid.UUID) -> list[SkillOption]:
    rows = await db.scalars(select(SkillDefinition).where(usable_by(team_id)).order_by(SkillDefinition.name))
    return [SkillOption.model_validate(r) for r in rows]


async def unusable(db: AsyncSession, team_id: uuid.UUID, ids: set[uuid.UUID]) -> set[uuid.UUID]:
    """哪些 Skill 这个团队现在不能用。顺便给能用的加共享锁，删除要等这次绑定或发布做完。"""
    if not ids:
        return set()
    stmt = select(SkillDefinition.id).where(SkillDefinition.id.in_(ids), usable_by(team_id)).with_for_update(read=True)
    return ids - set(await db.scalars(stmt))


async def ensure_usable(db: AsyncSession, team_id: uuid.UUID, ids: set[uuid.UUID]) -> None:
    if await unusable(db, team_id, ids):
        raise BadRequest("包含未启用或未授权给该团队的 Skill")


async def overview(
    db: AsyncSession, owner_team: uuid.UUID, visible_teams: set[uuid.UUID] | None, include: set[uuid.UUID]
) -> list[dict]:
    """Agent 工作台的 Skill 选择器用。规则和工具的一样：visible_teams 为 None 表示能看全部。只读。"""
    stmt = select(SkillDefinition).order_by(SkillDefinition.name)
    if visible_teams is not None:
        stmt = stmt.where(or_(SkillDefinition.id.in_(include), *[usable_by(t) for t in visible_teams]))
    rows = list(await db.scalars(stmt))
    ok_ids = set(
        await db.scalars(
            select(SkillDefinition.id).where(SkillDefinition.id.in_([s.id for s in rows]), usable_by(owner_team))
        )
    )
    out = []
    for s in rows:
        reason = None
        if s.id not in ok_ids:
            reason = "Skill 已停用" if s.status != "enabled" else "没授权给归属团队，请 Skill 管理员授权"
        out.append({"id": str(s.id), "name": s.name, "description": s.description, "usable": reason is None,
                    "reason": reason})  # fmt: skip
    return out
