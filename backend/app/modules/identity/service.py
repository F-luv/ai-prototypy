import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.errors import BadRequest, Conflict, Forbidden, NotFound, TooManyRequests, Unauthorized
from app.db.query import like, paginate
from app.modules.audit import service as audit
from app.modules.identity import login_guard
from app.modules.identity.models import User
from app.modules.identity.schemas import TeamBrief, UserCreate, UserDetail, UserOut, UserUpdate
from app.modules.organization import public as organization
from app.modules.permission import public as permission
from app.modules.permission.context import AccessContext


async def login(db: AsyncSession, username: str, password: str, ip: str | None) -> tuple[User, str]:
    if reason := await login_guard.check(username, ip):
        if await login_guard.first_block(reason, username, ip):
            audit.record(
                db, None, "auth.login_locked", "user", outcome="failure", username=username, ip=ip, reason=reason
            )
            await db.commit()
        raise TooManyRequests("登录失败次数过多，请稍后再试")
    user = await db.scalar(select(User).where(func.lower(User.username) == username.lower()))
    valid = await security.verify_password(password, user.password_hash if user else None)
    if not user or not valid or user.status != "active":
        audit.record(db, None, "auth.login", "user", outcome="failure", username=username, ip=ip)
        await db.commit()
        raise Unauthorized("账号或密码错误", code="LOGIN_FAILED")
    # 指纹取验证时的那份密码：期间密码被改，这次登录就无效
    tag = security.credential_tag(user.password_hash)
    await login_guard.succeeded(username, ip)
    user.last_login_at = datetime.now(UTC)
    audit.record(db, None, "auth.login", "user", user.id, username=user.username, ip=ip)
    await db.commit()
    return user, await security.create_session(user.id, tag)


async def logout(db: AsyncSession, ctx: AccessContext, token: str) -> None:
    await security.destroy_session(token)
    audit.record(db, ctx, "auth.logout", "user", ctx.user_id)
    await db.commit()


async def _locked(db: AsyncSession, user_id: uuid.UUID) -> User:
    """锁住账号并读最新数据。改密码、重置密码、改角色要排队，不能互相覆盖。"""
    stmt = select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
    user = await db.scalar(stmt)
    if not user:
        raise NotFound("用户不存在")
    return user


async def change_password(db: AsyncSession, ctx: AccessContext, old: str, new: str) -> None:
    user = await _locked(db, ctx.user_id)
    if not await security.verify_password(old, user.password_hash):
        raise BadRequest("原密码不正确")
    if old == new:
        raise BadRequest("新密码不能和原密码相同")
    security.validate_password(new)
    user.password_hash = await security.hash_password(new)
    user.must_change_password, user.password_set_by = False, None
    audit.record(db, ctx, "auth.change_password", "user", ctx.user_id)
    await db.commit()
    await security.destroy_all_sessions(ctx.user_id)


async def to_out(db: AsyncSession, users: list[User]) -> list[UserOut]:
    roles = await permission.role_ids_of(db, [u.id for u in users])
    return [UserOut.model_validate(u).model_copy(update={"role_ids": roles[u.id]}) for u in users]


async def list_users(db: AsyncSession, page: int, size: int, keyword: str, status: str):
    stmt = select(User).order_by(User.created_at.desc())
    if keyword:
        stmt = stmt.where(User.username.ilike(like(keyword)) | User.display_name.ilike(like(keyword)))
    if status:
        stmt = stmt.where(User.status == status)
    users, total = await paginate(db, stmt, page, size)
    return await to_out(db, users), total


async def _set_roles(db: AsyncSession, ctx: AccessContext, user_id: uuid.UUID, ids: list[uuid.UUID]) -> None:
    codes = await permission.permissions_of_roles(db, ids)
    ctx.require_can_delegate(codes)
    added = codes - await permission.permissions_of(db, user_id)
    await permission.require_safe_grant(db, [user_id], added)
    await permission.replace_user_roles(db, user_id, ids)


async def get_detail(db: AsyncSession, user_id: uuid.UUID) -> UserDetail:
    user = await db.get(User, user_id)
    if not user:
        raise NotFound("用户不存在")
    teams = await organization.memberships(db, user_id)
    return UserDetail(
        **(await to_out(db, [user]))[0].model_dump(),
        teams=[TeamBrief(id=m.team_id, name=m.team_name, member_role=m.member_role) for m in teams],
        permissions=sorted(await permission.permissions_of(db, user_id)),
    )


async def lookup(db: AsyncSession, ctx: AccessContext, username: str) -> list[User]:
    """按账号精确查找，给要添加成员的人用。不能用来浏览全部用户。"""
    if not (ctx.has("user:manage") or ctx.has("team:manage") or ctx.lead_team_ids):
        raise Forbidden("没有权限执行此操作")
    stmt = select(User).where(func.lower(User.username) == username.strip().lower(), User.status == "active")
    return list(await db.scalars(stmt))


async def create_user(db: AsyncSession, ctx: AccessContext, data: UserCreate) -> UserOut:
    if await db.scalar(select(User.id).where(func.lower(User.username) == data.username.lower())):
        raise Conflict("账号已存在")
    security.validate_password(data.password)
    user = User(
        username=data.username,
        display_name=data.display_name,
        email=data.email,
        password_hash=await security.hash_password(data.password),
        must_change_password=True,
        password_set_by=ctx.user_id,
        created_by=ctx.user_id,
    )
    db.add(user)
    await db.flush()
    await _set_roles(db, ctx, user.id, data.role_ids)
    audit.record(db, ctx, "user.create", "user", user.id, username_created=data.username)
    await db.commit()
    return (await to_out(db, [user]))[0]


async def _target(db: AsyncSession, ctx: AccessContext, user_id: uuid.UUID) -> User:
    user = await _locked(db, user_id)
    ctx.require_can_delegate(await permission.permissions_of(db, user_id))
    return user


async def update_user(db: AsyncSession, ctx: AccessContext, user_id: uuid.UUID, data: UserUpdate) -> UserOut:
    if {"role_ids", "status"} & data.model_fields_set:
        await permission.serialize_grants(db)
    user = await _target(db, ctx, user_id)
    changes = data.model_dump(exclude_unset=True)
    if user_id == ctx.user_id and ("role_ids" in changes or changes.get("status") == "disabled"):
        raise BadRequest("不能修改自己的角色或停用自己")
    role_ids = changes.pop("role_ids", None)
    for k, v in changes.items():
        setattr(user, k, v)
    user.updated_by = ctx.user_id
    if role_ids is not None:
        await _set_roles(db, ctx, user_id, role_ids)
    if role_ids is not None or "status" in changes:
        await permission.ensure_admin_remains(db)
    audit.record(db, ctx, "user.update", "user", user_id, fields=sorted(data.model_fields_set))
    await db.commit()
    if user.status == "disabled":
        await security.destroy_all_sessions(user_id)
    return (await to_out(db, [user]))[0]


async def reset_password(db: AsyncSession, ctx: AccessContext, user_id: uuid.UUID, new: str) -> None:
    user = await _target(db, ctx, user_id)
    # 知道密码就等于能登录对方账号，看到对方团队的内容
    if not ctx.is_admin and user.ever_in_team:
        raise Forbidden("加入过团队的账号，只能由平台管理员重置密码")
    security.validate_password(new)
    user.password_hash = await security.hash_password(new)
    user.must_change_password, user.password_set_by = True, ctx.user_id
    audit.record(db, ctx, "user.reset_password", "user", user_id)
    await db.commit()
    await security.destroy_all_sessions(user_id)
