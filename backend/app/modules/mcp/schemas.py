import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.response import InputSchema, Schema

AuthType = Literal["none", "bearer", "header"]


class ServerIn(InputSchema):
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9\-]{1,39}$")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=2000)
    transport: Literal["streamable_http", "stdio"]
    url: str | None = Field(None, max_length=500)
    launcher_key: str | None = Field(None, max_length=50)
    auth_type: AuthType = "none"
    auth_header: str | None = Field(None, pattern=r"^[A-Za-z0-9\-]{1,100}$")
    auth_secret: str | None = Field(None, min_length=1, max_length=2000)


class ServerUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=2000)
    url: str | None = Field(None, max_length=500)
    launcher_key: str | None = Field(None, max_length=50)
    auth_type: AuthType | None = None
    auth_header: str | None = Field(None, pattern=r"^[A-Za-z0-9\-]{1,100}$")
    auth_secret: str | None = Field(None, min_length=1, max_length=2000)
    status: Literal["enabled", "disabled"] | None = None


class ServerOut(Schema):
    id: uuid.UUID
    code: str
    name: str
    description: str
    transport: str
    url: str | None
    launcher_key: str | None
    auth_type: str
    auth_header: str | None
    auth_masked: str | None
    status: str
    health: str
    health_message: str | None
    last_checked_at: datetime | None
    tool_count: int = 0


class LauncherOut(Schema):
    key: str
    description: str


class CheckResult(Schema):
    ok: bool
    message: str
    tool_count: int = 0


class SyncResult(Schema):
    added: int
    updated: int
    missing: int
