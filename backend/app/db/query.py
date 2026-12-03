from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import Page


async def paginate(db: AsyncSession, stmt: Select[Any], page: int, size: int) -> tuple[list[Any], int]:
    total = await db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = (await db.scalars(stmt.limit(size).offset((page - 1) * size))).all()
    return list(rows), total or 0


def like(value: str) -> str:
    esc = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


def page_of(schema: Any, rows: list[Any], total: int, page: int, size: int) -> Page[Any]:
    return Page(items=[schema.model_validate(r) for r in rows], total=total, page=page, size=size)
