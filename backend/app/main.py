import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException

from app.api.router import api_router
from app.core.config import get_settings
from app.core.context import trace_id_var
from app.core.crypto import get_cipher
from app.core.errors import AppError, Concealed, Forbidden
from app.core.logging import setup_logging
from app.db.redis import get_redis
from app.db.session import get_engine
from app.modules.audit.service import record_denied

log = logging.getLogger("app.api")


def _error(status: int, code: str, message: str, details=None) -> JSONResponse:
    body = {"code": code, "message": message, "data": None, "trace_id": trace_id_var.get()}
    if details is not None:
        body["details"] = details
    return JSONResponse(body, status_code=status)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging(get_settings().log_level)
    get_cipher()  # 加密密钥有问题就直接启动失败
    yield
    await get_engine().dispose()
    await get_redis().aclose()


class TraceMiddleware:
    """纯 ASGI 中间件，不会缓冲 SSE 流。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        trace_id = uuid.uuid4().hex
        # 不在结束时清空：未处理异常由更外层返回，那时仍要用到编号。每个请求有独立的上下文。
        trace_id_var.set(trace_id)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *message["headers"],
                    (b"x-trace-id", trace_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                ]
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def _ping_database() -> None:
    async with get_engine().connect() as c:
        await c.execute(text("select 1"))


async def _ping_redis() -> None:
    await get_redis().ping()


def create_app() -> FastAPI:
    dev = get_settings().environment != "production"
    app = FastAPI(
        title="AI Agent Platform",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs" if dev else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if dev else None,
    )
    app.add_middleware(TraceMiddleware)
    app.include_router(api_router, prefix="/api/v1")

    @app.exception_handler(AppError)
    async def _app_error(request: Request, e: AppError):
        if e.http_status >= 500:
            log.error("app error: %s", e.message)
        if isinstance(e, Forbidden | Concealed) and (ctx := getattr(request.state, "ctx", None)):
            await record_denied(ctx, request.method, request.url.path, e.message)
        return _error(e.http_status, e.code, e.message, e.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError):
        # 不回显输入值，避免把密码带回响应或日志
        details = [{"loc": list(x["loc"]), "msg": x["msg"]} for x in e.errors()]
        return _error(422, "VALIDATION_ERROR", "参数不正确", details)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, e: HTTPException):
        return _error(e.status_code, f"HTTP_{e.status_code}", str(e.detail))

    @app.exception_handler(IntegrityError)
    async def _integrity(_: Request, e: IntegrityError):
        log.warning("integrity error: %s", type(e.orig).__name__)
        return _error(409, "CONFLICT", "数据冲突：内容重复，或仍被其他数据引用")

    @app.exception_handler(RedisConnectionError)
    @app.exception_handler(RedisTimeoutError)
    async def _redis_down(_: Request, e: Exception):
        # 会话和限流都靠 Redis。它不可用时一律拒绝，不放行
        log.error("redis unavailable: %s", type(e).__name__)
        return _error(503, "SERVICE_UNAVAILABLE", "服务暂时不可用，请稍后再试")

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, e: Exception):
        log.exception("unhandled error")
        return _error(500, "INTERNAL_ERROR", "服务器内部错误")

    @app.get("/health/live", include_in_schema=False)
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    async def ready():
        checks = {"database": _ping_database, "redis": _ping_redis}
        failed = []
        for name, check in checks.items():
            try:
                async with asyncio.timeout(3):
                    await check()
            except Exception as e:
                log.warning("not ready: %s (%s)", name, type(e).__name__)
                failed.append(name)
        if failed:
            return JSONResponse({"status": "unavailable", "failed": failed}, status_code=503)
        return {"status": "ok"}

    return app


app = create_app()
