import asyncio

from alembic import context

import app.db.models  # noqa: F401
from app.db.base import Base
from app.db.session import get_engine


def _run(connection):
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _main():
    async with get_engine().connect() as conn:
        # 多个容器同时启动时，只让一个执行迁移
        await conn.exec_driver_sql("select pg_advisory_lock(7203101)")
        await conn.commit()
        await conn.run_sync(_run)
        await conn.commit()
        await conn.exec_driver_sql("select pg_advisory_unlock(7203101)")
    await get_engine().dispose()


if context.is_offline_mode():
    raise SystemExit("只支持在线迁移")
asyncio.run(_main())
