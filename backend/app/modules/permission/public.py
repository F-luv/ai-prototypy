"""permission 对其他模块开放的接口。其他模块不能直接使用 permission.models。"""

import uuid
from collections.abc import Iterable

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest
from app.modules.identity import public as identity
from app.modules.permission.models import Permission, Role, RolePermission, UserRole

ADMIN = "system:admin"
EFFECTIVE_ADMIN = (ADMIN, "user:manage", "role:manage")
_ADMIN_LOCK = 7203102


async def permissions_of(db: AsyncSession, user_id: uuid.UUID) -> set[str]:
    stmt = (
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .join(UserRole, UserRole.role_id == RolePermission.role_id)
        .where(UserRole.user_id == user_id)
    )
    return set(await db.scalars(stmt))


async def permissions_of_roles(db: AsyncSession, role_ids: Iterable[uuid.UUID]) -> set[str]:
    wanted = set(role_ids)
    if len((await db.scalars(select(Role.id).where(Role.id.in_(wanted)))).all()) != len(wanted):
        raise BadRequest("角色不存在")
    stmt = (
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id.in_(wanted))
    )
    return set(await db.scalars(stmt))


async def role_ids_of(db: AsyncSession, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
    out: dict[uuid.UUID, list[uuid.UUID]] = {i: [] for i in user_ids}
    for uid, rid in await db.execute(select(UserRole.user_id, UserRole.role_id).where(UserRole.user_id.in_(set(out)))):
        out[uid].append(rid)
    return out


async def replace_user_roles(db: AsyncSession, user_id: uuid.UUID, role_ids: Iterable[uuid.UUID]) -> None:
    """只负责写入。能不能授予由调用方先检查。"""
    await db.execute(delete(UserRole).where(UserRole.user_id == user_id))
    db.add_all([UserRole(user_id=user_id, role_id=r) for r in set(role_ids)])


async def require_safe_grant(db: AsyncSession, user_ids: Iterable[uuid.UUID], added: set[str]) -> None:
    """账号还在用临时密码时，设密码的人也能登录它。所以不能给它增加设密码的人自己没有的权限。"""
    if not added:
        return
    for setter in await identity.pending_password_setters(db, user_ids):
        if not added <= await permissions_of(db, setter):
            raise BadRequest("对方还没有修改初始密码，暂时不能增加权限", code="PASSWORD_CHANGE_PENDING")


async def user_ids_of_role(db: AsyncSession, role_id: uuid.UUID) -> set[uuid.UUID]:
    return set(await db.scalars(select(UserRole.user_id).where(UserRole.role_id == role_id)))


async def serialize_grants(db: AsyncSession) -> None:
    """改用户角色、账号状态、角色权限之前先调用：全平台排队，避免并发绕过检查或互相死锁。"""
    await db.execute(text("select pg_advisory_xact_lock(:k)"), {"k": _ADMIN_LOCK})


async def ensure_admin_remains(db: AsyncSession) -> None:
    """提交前调用：至少留一个有效管理员，即账号正常，并且能管用户和角色。调用前必须先 serialize_grants。"""
    await db.flush()
    stmt = (
        select(UserRole.user_id)
        .join(RolePermission, RolePermission.role_id == UserRole.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(Permission.code.in_(EFFECTIVE_ADMIN))
        .group_by(UserRole.user_id)
        .having(func.count(Permission.code.distinct()) == len(EFFECTIVE_ADMIN))
    )
    if not await identity.count_active(db, await db.scalars(stmt)):
        raise BadRequest("平台至少要保留一个可用的管理员")
