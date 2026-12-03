from typing import Annotated

from fastapi import Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import Forbidden, Unauthorized
from app.core.security import SESSION_COOKIE, resolve_session
from app.db.session import get_db
from app.modules.identity.public import get_account
from app.modules.permission.context import AccessContext, load_context

Db = Annotated[AsyncSession, Depends(get_db)]
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def client_ip(request: Request) -> str | None:
    if get_settings().trusted_proxy and (real := request.headers.get("x-real-ip")):
        return real
    return request.client.host if request.client else None


def check_csrf(request: Request) -> None:
    """Cookie 登录要防跨站请求：其他网站无法带上这个自定义请求头。"""
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-requested-with") != "aap":
        raise Forbidden("缺少请求来源校验头", code="CSRF_CHECK_FAILED")


async def current_context(request: Request, db: Db) -> AccessContext:
    check_csrf(request)
    token = request.cookies.get(SESSION_COOKIE)
    session = await resolve_session(token) if token else None
    user = await get_account(db, session[0]) if session else None
    if session is None or user is None or not user.is_active or user.credential_tag != session[1]:
        raise Unauthorized("请先登录")
    if user.must_change_password and not request.url.path.startswith("/api/v1/auth/"):
        raise Forbidden("请先修改初始密码", code="PASSWORD_CHANGE_REQUIRED")
    ctx = await load_context(db, user, client_ip(request))
    request.state.ctx = ctx  # 越权被拒时，审计要知道是谁
    return ctx


Ctx = Annotated[AccessContext, Depends(current_context)]


def require(*codes: str):
    async def dep(ctx: Ctx) -> AccessContext:
        ctx.require(*codes)
        return ctx

    return Depends(dep)
