import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from app.api.deps import Ctx, Db, PageNo, PageSize, check_csrf, client_ip, require
from app.core import security
from app.core.config import get_settings
from app.core.response import ApiResponse, Page, ok
from app.modules.identity import service
from app.modules.identity.schemas import (
    ChangePasswordIn,
    LoginIn,
    MeOut,
    ResetPasswordIn,
    TeamBrief,
    UserBrief,
    UserCreate,
    UserDetail,
    UserOut,
    UserUpdate,
)
from app.modules.organization import public as organization

auth_router = APIRouter(prefix="/auth", tags=["认证"])
router = APIRouter(prefix="/users", tags=["用户"])
Manage = require("user:manage")


@auth_router.post("/login", response_model=ApiResponse[None])
async def login(data: LoginIn, request: Request, response: Response, db: Db):
    check_csrf(request)
    s = get_settings()
    _, token = await service.login(db, data.username, data.password, client_ip(request))
    response.set_cookie(
        security.SESSION_COOKIE,
        token,
        max_age=s.session_ttl_seconds,
        httponly=True,
        secure=s.cookie_secure,
        samesite="strict",
        path="/api",
    )
    return ok()


@auth_router.post("/logout", response_model=ApiResponse[None])
async def logout(request: Request, response: Response, ctx: Ctx, db: Db):
    await service.logout(db, ctx, request.cookies[security.SESSION_COOKIE])
    response.delete_cookie(security.SESSION_COOKIE, path="/api")
    return ok()


@auth_router.get("/me", response_model=ApiResponse[MeOut])
async def me(ctx: Ctx, db: Db):
    teams = await organization.memberships(db, ctx.user_id)
    u = ctx.user
    return ok(
        MeOut(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            email=u.email,
            must_change_password=u.must_change_password,
            permissions=sorted(ctx.permissions),
            teams=[TeamBrief(id=t.team_id, name=t.team_name, member_role=t.member_role) for t in teams],
        )
    )


@auth_router.post("/change-password", response_model=ApiResponse[None])
async def change_password(data: ChangePasswordIn, ctx: Ctx, db: Db):
    await service.change_password(db, ctx, data.old_password, data.new_password)
    return ok(message="密码已修改，请重新登录")


@router.get("", response_model=ApiResponse[Page[UserOut]], dependencies=[Manage])
async def list_users(db: Db, page: PageNo = 1, size: PageSize = 20, keyword: str = "", status: str = ""):
    items, total = await service.list_users(db, page, size, keyword, status)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.get("/lookup", response_model=ApiResponse[list[UserBrief]])
async def lookup(ctx: Ctx, db: Db, username: Annotated[str, Query(min_length=1, max_length=50)]):
    return ok([UserBrief.model_validate(u) for u in await service.lookup(db, ctx, username)])


@router.get("/{user_id}", response_model=ApiResponse[UserDetail], dependencies=[Manage])
async def detail(user_id: uuid.UUID, db: Db):
    return ok(await service.get_detail(db, user_id))


@router.post("", response_model=ApiResponse[UserOut], dependencies=[Manage])
async def create_user(data: UserCreate, ctx: Ctx, db: Db):
    return ok(await service.create_user(db, ctx, data))


@router.patch("/{user_id}", response_model=ApiResponse[UserOut], dependencies=[Manage])
async def update_user(user_id: uuid.UUID, data: UserUpdate, ctx: Ctx, db: Db):
    return ok(await service.update_user(db, ctx, user_id, data))


@router.post("/{user_id}/reset-password", response_model=ApiResponse[None], dependencies=[Manage])
async def reset_password(user_id: uuid.UUID, data: ResetPasswordIn, ctx: Ctx, db: Db):
    await service.reset_password(db, ctx, user_id, data.new_password)
    return ok()
