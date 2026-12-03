import uuid

from fastapi import APIRouter

from app.api.deps import Ctx, Db, PageNo, PageSize, require
from app.core.response import ApiResponse, Page, Schema, ok
from app.modules.organization import service
from app.modules.organization.schemas import (
    MemberIn,
    MemberOut,
    OrgOut,
    OrgUpdate,
    TeamCreate,
    TeamOut,
    TeamUpdate,
)

org_router = APIRouter(prefix="/organization", tags=["组织"])
router = APIRouter(prefix="/teams", tags=["团队"])
Manage = require("team:manage")


class TeamOption(Schema):
    id: uuid.UUID
    name: str


@org_router.get("", response_model=ApiResponse[OrgOut])
async def get_org(ctx: Ctx, db: Db):
    return ok(OrgOut.model_validate(await service.get_org(db)))


@org_router.put("", response_model=ApiResponse[OrgOut], dependencies=[require("org:manage")])
async def update_org(data: OrgUpdate, ctx: Ctx, db: Db):
    return ok(OrgOut.model_validate(await service.update_org(db, ctx, data)))


@router.get("/options", response_model=ApiResponse[list[TeamOption]])
async def team_options(ctx: Ctx, db: Db):
    """下拉选择用。管理授权的人能看到全部团队名，其他人只看到自己的团队。"""
    return ok([TeamOption.model_validate(t) for t in await service.list_options(db, ctx)])


@router.get("", response_model=ApiResponse[Page[TeamOut]])
async def list_teams(ctx: Ctx, db: Db, page: PageNo = 1, size: PageSize = 20, keyword: str = ""):
    items, total = await service.list_teams(db, ctx, page, size, keyword)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.post("", response_model=ApiResponse[TeamOut], dependencies=[Manage])
async def create_team(data: TeamCreate, ctx: Ctx, db: Db):
    return ok(TeamOut.model_validate(await service.create_team(db, ctx, data)))


@router.patch("/{team_id}", response_model=ApiResponse[TeamOut], dependencies=[Manage])
async def update_team(team_id: uuid.UUID, data: TeamUpdate, ctx: Ctx, db: Db):
    return ok(TeamOut.model_validate(await service.update_team(db, ctx, team_id, data)))


@router.get("/{team_id}/members", response_model=ApiResponse[list[MemberOut]])
async def list_members(team_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.list_members(db, ctx, team_id))


@router.put("/{team_id}/members", response_model=ApiResponse[None])
async def put_member(team_id: uuid.UUID, data: MemberIn, ctx: Ctx, db: Db):
    await service.put_member(db, ctx, team_id, data)
    return ok()


@router.delete("/{team_id}/members/{user_id}", response_model=ApiResponse[None])
async def remove_member(team_id: uuid.UUID, user_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.remove_member(db, ctx, team_id, user_id)
    return ok()
