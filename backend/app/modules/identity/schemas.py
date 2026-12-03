import uuid
from datetime import datetime

from pydantic import Field

from app.core.response import InputSchema, Schema


class LoginIn(InputSchema):
    username: str = Field(max_length=50, pattern=r"^[^\x00-\x1f]*$")
    password: str = Field(max_length=200)


class ChangePasswordIn(InputSchema):
    old_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


class TeamBrief(Schema):
    id: uuid.UUID
    name: str
    member_role: str


class UserBrief(Schema):
    id: uuid.UUID
    username: str
    display_name: str


class MeOut(Schema):
    id: uuid.UUID
    username: str
    display_name: str
    email: str | None
    must_change_password: bool
    permissions: list[str]
    teams: list[TeamBrief]


class UserCreate(InputSchema):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.\-]{3,50}$")
    display_name: str = Field(min_length=1, max_length=100)
    email: str | None = Field(None, max_length=200)
    password: str = Field(max_length=200)
    role_ids: list[uuid.UUID] = []


class UserUpdate(InputSchema):
    display_name: str | None = Field(None, min_length=1, max_length=100)
    email: str | None = Field(None, max_length=200)
    status: str | None = Field(None, pattern="^(active|disabled)$")
    role_ids: list[uuid.UUID] | None = None


class ResetPasswordIn(InputSchema):
    new_password: str = Field(max_length=200)


class UserOut(Schema):
    id: uuid.UUID
    username: str
    display_name: str
    email: str | None
    status: str
    must_change_password: bool
    last_login_at: datetime | None
    created_at: datetime
    role_ids: list[uuid.UUID] = []


class UserDetail(UserOut):
    """一个用户的角色、团队，以及合起来实际拥有的权限。"""

    teams: list[TeamBrief] = []
    permissions: list[str] = []
