"""identity 对其他模块开放的只读接口。其他模块不能直接使用 identity.models。"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import credential_tag
from app.modules.identity.models import User


@dataclass(frozen=True)
class Account:
    """账号信息，不含密码哈希。"""

    id: uuid.UUID
    username: str
    display_name: str
    email: str | None
    status: str
    must_change_password: bool
    credential_tag: str = field(default="", repr=False)

    @property
    def is_active(self) -> bool:
        return self.status == "active"


def _account(u: User) -> Account:
    return Account(
        u.id, u.username, u.display_name, u.email, u.status, u.must_change_password, credential_tag(u.password_hash)
    )


async def get_account(db: AsyncSession, user_id: uuid.UUID) -> Account | None:
    user = await db.get(User, user_id)
    return _account(user) if user else None


async def accounts(db: AsyncSession, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Account]:
    rows = await db.scalars(select(User).where(User.id.in_(set(user_ids))))
    return {u.id: _account(u) for u in rows}


async def count_active(db: AsyncSession, user_ids: Iterable[uuid.UUID]) -> int:
    stmt = select(func.count()).select_from(User).where(User.id.in_(set(user_ids)), User.status == "active")
    return await db.scalar(stmt) or 0


async def mark_joined_team(db: AsyncSession, user_id: uuid.UUID) -> None:
    """由 organization 在添加成员时调用。只会变成是，不会变回否。"""
    await db.execute(update(User).where(User.id == user_id).values(ever_in_team=True))


async def pending_password_setters(db: AsyncSession, user_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """这些账号里，还在用临时密码的，是谁设的密码。加锁，防止检查后密码又被重置。"""
    stmt = select(User).where(User.id.in_(set(user_ids))).order_by(User.id).with_for_update()
    rows = await db.scalars(stmt.execution_options(populate_existing=True))
    return {u.password_set_by for u in rows if u.must_change_password and u.password_set_by}
