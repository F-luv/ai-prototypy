import uuid

from pydantic import Field

from app.core.response import InputSchema, Schema


class PermissionOut(Schema):
    code: str
    name: str
    module: str


class RoleOut(Schema):
    id: uuid.UUID
    code: str
    name: str
    description: str
    is_system: bool
    permissions: list[str] = []


class RoleUpdate(InputSchema):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=2000)
    permissions: list[str] = []


class RoleIn(RoleUpdate):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{2,49}$")
