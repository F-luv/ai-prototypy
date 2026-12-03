import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter

from app.api.deps import Db, PageNo, PageSize, require
from app.core.response import ApiResponse, Page, Schema, ok
from app.db.query import page_of
from app.modules.audit import service

router = APIRouter(prefix="/audit-logs", tags=["审计"], dependencies=[require("audit:view")])


class AuditOut(Schema):
    id: uuid.UUID
    created_at: datetime
    user_id: uuid.UUID | None
    username: str | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    detail: dict[str, Any]
    ip: str | None
    trace_id: str | None


@router.get("", response_model=ApiResponse[Page[AuditOut]])
async def list_logs(db: Db, page: PageNo = 1, size: PageSize = 20, keyword: str = "", outcome: str = ""):
    rows, total = await service.list_logs(db, page, size, keyword, outcome)
    return ok(page_of(AuditOut, rows, total, page, size))
