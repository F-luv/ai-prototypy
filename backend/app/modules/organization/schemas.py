import uuid
from datetime import datetime

from pydantic import Field

from app.core.response import InputSchema, Schema


class OrgOut(Schema):
    id: uuid.UUID
    name: str
    code: str
    description: str


class OrgUpdate(InputSchema):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=2000)


class TeamCreate(InputSchema):
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,49}$")
    description: str = Field("", max_length=2000)


class TeamUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=2000)
    status: str | None = Field(None, pattern="^(active|disabled)$")


class TeamOut(Schema):
    id: uuid.UUID
    name: str
    code: str
    description: str
    status: str
    created_at: datetime
    member_count: int = 0


class MemberIn(InputSchema):
    user_id: uuid.UUID
    member_role: str = Field("member", pattern="^(lead|member)$")


class MemberOut(Schema):
    user_id: uuid.UUID
    username: str
    display_name: str
    member_role: str
