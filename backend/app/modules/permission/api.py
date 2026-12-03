import uuid

from fastapi import APIRouter

from app.api.deps import Ctx, Db, require
from app.core.errors import Forbidden
from app.core.response import ApiResponse, ok
from app.modules.permission import service
from app.modules.permission.schemas import PermissionOut, RoleIn, RoleOut, RoleUpdate

router = APIRouter(prefix="/roles", tags=["角色与权限"])
Manage = require("role:manage")


@router.get("/permissions", response_model=ApiResponse[list[PermissionOut]], dependencies=[Manage])
async def list_permissions(db: Db):
    return ok([PermissionOut.model_validate(p) for p in await service.list_permissions(db)])


@router.get("", response_model=ApiResponse[list[RoleOut]])
async def list_roles(ctx: Ctx, db: Db):
    if not (ctx.has("role:manage") or ctx.has("user:manage")):
        raise Forbidden("没有权限执行此操作")
    return ok(await service.list_roles(db))


@router.post("", response_model=ApiResponse[RoleOut], dependencies=[Manage])
async def create_role(data: RoleIn, ctx: Ctx, db: Db):
    return ok(await service.create_role(db, ctx, data))


@router.put("/{role_id}", response_model=ApiResponse[RoleOut], dependencies=[Manage])
async def update_role(role_id: uuid.UUID, data: RoleUpdate, ctx: Ctx, db: Db):
    return ok(await service.update_role(db, ctx, role_id, data))


@router.delete("/{role_id}", response_model=ApiResponse[None], dependencies=[Manage])
async def delete_role(role_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.delete_role(db, ctx, role_id)
    return ok()
