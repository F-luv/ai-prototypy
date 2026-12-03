import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Conflict, NotFound
from app.modules.audit import service as audit
from app.modules.permission.context import AccessContext
from app.modules.permission.models import Permission, Role, RolePermission, UserRole
from app.modules.permission.public import ensure_admin_remains, require_safe_grant, serialize_grants, user_ids_of_role
from app.modules.permission.schemas import RoleIn, RoleOut, RoleUpdate


async def list_permissions(db: AsyncSession) -> list[Permission]:
    return list(await db.scalars(select(Permission).order_by(Permission.module, Permission.code)))


async def codes_of(db: AsyncSession, role_id: uuid.UUID) -> set[str]:
    stmt = (
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role_id)
    )
    return set(await db.scalars(stmt))


async def to_out(db: AsyncSession, role: Role) -> RoleOut:
    return RoleOut.model_validate(role).model_copy(update={"permissions": sorted(await codes_of(db, role.id))})


async def list_roles(db: AsyncSession) -> list[RoleOut]:
    return [await to_out(db, r) for r in (await db.scalars(select(Role).order_by(Role.created_at))).all()]


async def _set_permissions(db: AsyncSession, ctx: AccessContext, role_id: uuid.UUID, codes: list[str]) -> None:
    wanted = set(codes)
    ctx.require_can_delegate(wanted)
    perms = (await db.scalars(select(Permission).where(Permission.code.in_(wanted)))).all()
    if len(perms) != len(wanted):
        raise BadRequest("包含不存在的权限")
    await db.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
    db.add_all([RolePermission(role_id=role_id, permission_id=p.id) for p in perms])


async def create_role(db: AsyncSession, ctx: AccessContext, data: RoleIn) -> RoleOut:
    if await db.scalar(select(Role.id).where(Role.code == data.code)):
        raise Conflict("角色编码已存在")
    role = Role(code=data.code, name=data.name, description=data.description, created_by=ctx.user_id)
    db.add(role)
    await db.flush()
    await _set_permissions(db, ctx, role.id, data.permissions)
    audit.record(db, ctx, "role.create", "role", role.id, permissions=data.permissions)
    await db.commit()
    return await to_out(db, role)


async def _editable(db: AsyncSession, ctx: AccessContext, role_id: uuid.UUID) -> Role:
    await serialize_grants(db)
    # 锁住角色：删除、修改和分配不能同时进行
    role = await db.scalar(select(Role).where(Role.id == role_id).with_for_update())
    if not role:
        raise NotFound("角色不存在")
    if role.is_system:
        raise BadRequest("内置角色不能修改")
    ctx.require_can_delegate(await codes_of(db, role_id))
    return role


async def update_role(db: AsyncSession, ctx: AccessContext, role_id: uuid.UUID, data: RoleUpdate) -> RoleOut:
    role = await _editable(db, ctx, role_id)
    role.name, role.description, role.updated_by = data.name, data.description, ctx.user_id
    added = set(data.permissions) - await codes_of(db, role_id)
    await _set_permissions(db, ctx, role_id, data.permissions)
    await require_safe_grant(db, await user_ids_of_role(db, role_id), added)
    await ensure_admin_remains(db)
    audit.record(db, ctx, "role.update", "role", role_id, permissions=data.permissions)
    await db.commit()
    return await to_out(db, role)


async def delete_role(db: AsyncSession, ctx: AccessContext, role_id: uuid.UUID) -> None:
    role = await _editable(db, ctx, role_id)
    if await db.scalar(select(func.count()).select_from(UserRole).where(UserRole.role_id == role_id)):
        raise Conflict("还有用户在使用这个角色")
    await db.delete(role)
    await ensure_admin_remains(db)
    audit.record(db, ctx, "role.delete", "role", role_id)
    await db.commit()
