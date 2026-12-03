import uuid
from datetime import datetime
from typing import Any, Literal

from app.core.response import InputSchema, Schema


class ToolOut(Schema):
    id: uuid.UUID
    server_id: uuid.UUID
    server_code: str = ""
    server_name: str = ""
    tool_name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    enabled: bool
    available: bool
    permission_policy: str
    scope: str
    team_ids: list[uuid.UUID] = []
    updated_at: datetime


class ToolUpdate(InputSchema):
    enabled: bool | None = None
    permission_policy: Literal["allow", "confirm", "deny"] | None = None
    scope: Literal["global", "team"] | None = None
    team_ids: list[uuid.UUID] | None = None


class ToolOption(Schema):
    """Agent 开发者绑定工具时看到的信息。"""

    id: uuid.UUID
    server_name: str
    tool_name: str
    description: str
    permission_policy: str
