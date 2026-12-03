import uuid

from fastapi import APIRouter

from app.api.deps import Ctx, Db, PageNo, PageSize, require
from app.core.response import ApiResponse, Page, ok
from app.modules.skill import service
from app.modules.skill.schemas import SkillIn, SkillOption, SkillOut, SkillUpdate

router = APIRouter(prefix="/skills", tags=["Skills"])
Manage = require("skill:manage")


@router.get("", response_model=ApiResponse[Page[SkillOut]], dependencies=[Manage])
async def list_skills(db: Db, page: PageNo = 1, size: PageSize = 20, keyword: str = ""):
    items, total = await service.list_skills(db, page, size, keyword)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.get("/options", response_model=ApiResponse[list[SkillOption]], dependencies=[require("agent:manage")])
async def options(team_id: uuid.UUID, ctx: Ctx, db: Db):
    ctx.require_team(team_id)
    return ok(await service.options_for_team(db, team_id))


@router.post("", response_model=ApiResponse[SkillOut], dependencies=[Manage])
async def create_skill(data: SkillIn, ctx: Ctx, db: Db):
    return ok(await service.create_skill(db, ctx, data))


@router.patch("/{skill_id}", response_model=ApiResponse[SkillOut], dependencies=[Manage])
async def update_skill(skill_id: uuid.UUID, data: SkillUpdate, ctx: Ctx, db: Db):
    return ok(await service.update_skill(db, ctx, skill_id, data))


@router.delete("/{skill_id}", response_model=ApiResponse[None], dependencies=[Manage])
async def delete_skill(skill_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.delete_skill(db, ctx, skill_id)
    return ok()
