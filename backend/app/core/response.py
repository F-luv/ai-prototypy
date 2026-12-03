from typing import Any

from pydantic import BaseModel, ConfigDict

from app.core.context import trace_id_var


class ApiResponse[T](BaseModel):
    code: str = "OK"
    message: str = "ok"
    data: T | None = None
    trace_id: str = ""


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    size: int


class Schema(BaseModel):
    """输出结构的基类：可以从 ORM 对象读取，但永远只输出声明过的字段。"""

    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class InputSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, protected_namespaces=())


def ok(data: Any = None, message: str = "ok") -> dict[str, Any]:
    return {"code": "OK", "message": message, "data": data, "trace_id": trace_id_var.get()}
