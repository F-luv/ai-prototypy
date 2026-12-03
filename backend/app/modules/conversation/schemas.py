import uuid
from datetime import datetime

from pydantic import Field

from app.core.response import InputSchema, Schema


class ConversationIn(InputSchema):
    agent_id: uuid.UUID
    team_id: uuid.UUID
    title: str = Field("新会话", min_length=1, max_length=200)


class TestConversationIn(InputSchema):
    agent_id: uuid.UUID


class RenameIn(InputSchema):
    title: str = Field(min_length=1, max_length=200)


class SendIn(InputSchema):
    content: str = Field(min_length=1, max_length=100_000)


class ConversationOut(Schema):
    id: uuid.UUID
    title: str
    agent_id: uuid.UUID
    agent_name: str = ""
    team_id: uuid.UUID
    is_test: bool
    created_at: datetime
    updated_at: datetime


class MessageOut(Schema):
    id: uuid.UUID
    seq: int
    role: str
    content: str
    execution_id: uuid.UUID | None
    created_at: datetime
