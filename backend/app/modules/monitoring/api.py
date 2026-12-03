from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import Db, require
from app.core.response import ApiResponse, Schema, ok
from app.modules.monitoring import service

router = APIRouter(prefix="/monitoring", tags=["监控"], dependencies=[require("execution:view_all")])


class Tokens(Schema):
    calls: int
    input_tokens: int
    output_tokens: int


class Daily(Tokens):
    day: date


class ByModel(Tokens):
    name: str
    errors: int
    avg_duration_ms: int | None


class ByAgent(Tokens):
    name: str


class StatusCount(Schema):
    status: str
    count: int


class ToolUsage(Schema):
    name: str
    calls: int
    failures: int


class UsageOut(Schema):
    daily: list[Daily]
    by_model: list[ByModel]
    by_agent: list[ByAgent]
    executions: list[StatusCount]
    tools: list[ToolUsage]


@router.get("/usage", response_model=ApiResponse[UsageOut])
async def usage(db: Db, days: Annotated[int, Query(ge=1, le=90)] = 14):
    return ok(UsageOut.model_validate(await service.usage(db, days)))
