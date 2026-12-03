"""统一异常。业务代码只抛 AppError 的子类，由全局处理器转成统一响应。"""

from typing import Any


class AppError(Exception):
    code = "INTERNAL_ERROR"
    http_status = 500

    def __init__(self, message: str, *, details: Any = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details
        if code:
            self.code = code


class BadRequest(AppError):
    code, http_status = "BAD_REQUEST", 400


class Unauthorized(AppError):
    code, http_status = "UNAUTHORIZED", 401


class Forbidden(AppError):
    code, http_status = "FORBIDDEN", 403


class NotFound(AppError):
    """资源不存在，或当前用户无权知道它存在。"""

    code, http_status = "NOT_FOUND", 404


class Concealed(NotFound):
    """越权访问。对外表现和“不存在”一样，但会记入审计。"""


class Conflict(AppError):
    code, http_status = "CONFLICT", 409


class TooManyRequests(AppError):
    code, http_status = "TOO_MANY_REQUESTS", 429


class UpstreamError(AppError):
    code, http_status = "UPSTREAM_ERROR", 502
