import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base, IdMixin


class Conversation(AuditedMixin, Base):
    __tablename__ = "conversation"
    __table_args__ = (Index("ix_conversation_user_updated", "user_id", "updated_at"),)
    title: Mapped[str] = mapped_column(String(200))
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_definition.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_user.id"))
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_team.id"))
    is_test: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default="active")
    # 会话开始时填的输入变量值，整个会话固定；要改就新建会话。只有本人能看
    variables: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))


class Message(IdMixin, Base):
    __tablename__ = "message"
    __table_args__ = (
        UniqueConstraint("conversation_id", "seq"),
        CheckConstraint("role in ('user','assistant')", name="ck_message_role"),
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversation.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column()
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("execution.id", use_alter=True, name="fk_message_execution"), index=True
    )
    # 重新执行后，旧回答保留但不再出现在上下文里。
    superseded: Mapped[bool] = mapped_column(default=False)
