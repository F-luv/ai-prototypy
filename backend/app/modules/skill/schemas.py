import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.response import InputSchema, Schema


class SkillIn(InputSchema):
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,49}$")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=2000)
    scope: Literal["global", "team"] = "team"
    team_ids: list[uuid.UUID] = []
    instructions: str = Field(min_length=1, max_length=50_000)


class SkillUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=2000)
    scope: Literal["global", "team"] | None = None
    team_ids: list[uuid.UUID] | None = None
    status: Literal["enabled", "disabled"] | None = None
    # 修改说明会生成新版本
    instructions: str | None = Field(None, min_length=1, max_length=50_000)


class SkillOut(Schema):
    id: uuid.UUID
    code: str
    name: str
    description: str
    scope: str
    status: str
    updated_at: datetime
    team_ids: list[uuid.UUID] = []
    version_no: int = 0
    instructions: str = ""


class SkillOption(Schema):
    id: uuid.UUID
    name: str
    description: str
