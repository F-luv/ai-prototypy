import uuid
from datetime import datetime
from typing import Annotated

from pydantic import Field

from app.core.response import InputSchema, Schema

Variables = Annotated[dict[str, str], Field(max_length=20)]


class ConversationIn(InputSchema):
    agent_id: uuid.UUID
    team_id: uuid.UUID
    title: str = Field("新会话", min_length=1, max_length=200)
    # 输入变量的值，整个会话固定。要改就新建会话
    variables: Variables = {}


class TestConversationIn(InputSchema):
    agent_id: uuid.UUID
    variables: Variables = {}


class RenameIn(InputSchema):
    title: str = Field(min_length=1, max_length=200)


class SendIn(InputSchema):
    content: str = Field(min_length=1, max_length=100_000)
    # 调试会话必须带上看到的草稿 revision：保证调试的就是界面上那份已保存的草稿。普通会话不用
    expected_revision: int | None = Field(None, ge=0)


class RerunIn(InputSchema):
    expected_revision: int | None = Field(None, ge=0)


class ConversationOut(Schema):
    id: uuid.UUID
    title: str
    agent_id: uuid.UUID
    agent_name: str = ""
    team_id: uuid.UUID
    is_test: bool
    variables: dict[str, str] = {}
    created_at: datetime
    updated_at: datetime


class MessageOut(Schema):
    id: uuid.UUID
    seq: int
    role: str
    content: str
    execution_id: uuid.UUID | None
    created_at: datetime
