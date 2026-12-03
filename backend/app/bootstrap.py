"""写入权限、内置角色、组织，并创建首个管理员。可重复执行。

管理员账号只在没有任何管理员时创建，密码必须由 AAP_ADMIN_PASSWORD 提供，没有默认值。
"""

import asyncio
import os
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import hash_password, validate_password
from app.db.session import get_engine, get_sessionmaker
from app.modules.identity.models import User
from app.modules.organization.models import Organization
from app.modules.permission.catalog import PERMISSIONS, ROLES
from app.modules.permission.models import Permission, Role, RolePermission, UserRole


async def seed_base(db: AsyncSession) -> None:
    perms = {p.code: p for p in await db.scalars(select(Permission))}
    for code, (name, module) in PERMISSIONS.items():
        if code not in perms:
            perms[code] = Permission(code=code, name=name, module=module)
            db.add(perms[code])
    await db.flush()
    for code, (name, codes) in ROLES.items():
        role = await db.scalar(select(Role).where(Role.code == code))
        if not role:
            role = Role(code=code, name=name, is_system=True)
            db.add(role)
            await db.flush()
        have = set(await db.scalars(select(RolePermission.permission_id).where(RolePermission.role_id == role.id)))
        for c in codes:
            if perms[c].id not in have:
                db.add(RolePermission(role_id=role.id, permission_id=perms[c].id))
    if not await db.scalar(select(Organization.id).limit(1)):
        db.add(Organization(name=os.environ.get("AAP_ORG_NAME", "我的企业"), code="default"))
    await db.commit()


async def ensure_admin(db: AsyncSession, username: str, password: str | None) -> bool:
    role = await db.scalar(select(Role).where(Role.code == "platform_admin"))
    if await db.scalar(select(UserRole.id).where(UserRole.role_id == role.id).limit(1)):
        return False
    if not password:
        raise AppError("首次部署必须设置 AAP_ADMIN_PASSWORD")
    validate_password(password)
    user = User(
        username=username,
        display_name="平台管理员",
        password_hash=await hash_password(password),
        must_change_password=os.environ.get("AAP_ADMIN_FORCE_CHANGE", "true").lower() != "false",
    )
    db.add(user)
    await db.flush()
    db.add(UserRole(user_id=user.id, role_id=role.id))
    await db.commit()
    return True


async def main() -> None:
    async with get_sessionmaker()() as db:
        await seed_base(db)
        username = os.environ.get("AAP_ADMIN_USERNAME", "admin")
        created = await ensure_admin(db, username, os.environ.get("AAP_ADMIN_PASSWORD"))
        print(f"管理员 {username} 已创建" if created else "管理员已存在，跳过")
    await get_engine().dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except AppError as e:
        sys.exit(f"初始化失败：{e.message}")
