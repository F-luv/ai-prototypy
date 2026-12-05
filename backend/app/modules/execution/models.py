import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin


class Execution(IdMixin, Base):
    __tablename__ = "execution"
    __table_args__ = (
        # 一个会话同一时间只能有一个在跑的执行
        Index(
            "uq_execution_active",
            "conversation_id",
            unique=True,
            postgresql_where=text("status in ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL')"),
        ),
        Index("ix_execution_status_created", "status", "created_at"),
        Index("ix_execution_team_created", "team_id", "created_at"),
        CheckConstraint(
            "status in ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL','COMPLETED','FAILED','CANCELLED')",
            name="ck_execution_status",
        ),
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversation.id"), index=True)
    user_message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("message.id"))
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_definition.id"))
    agent_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_version.id"))
    runtime_type: Mapped[str] = mapped_column(String(20))
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_deployment.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_user.id"), index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_team.id"))
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    start_time: Mapped[datetime | None] = mapped_column()
    end_time: Mapped[datetime | None] = mapped_column()
    duration_ms: Mapped[int | None] = mapped_column()
    error_code: Mapped[str | None] = mapped_column(String(50))
    error_message: Mapped[str | None] = mapped_column(Text)
    result: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    # 取消是两步：先记录请求，Worker 确认停下后才改状态。
    cancel_requested_at: Mapped[datetime | None] = mapped_column()
    cancel_requested_by: Mapped[uuid.UUID | None] = mapped_column()
    terminated_at: Mapped[datetime | None] = mapped_column()
    worker_id: Mapped[str | None] = mapped_column(String(100))
    lease_expires_at: Mapped[datetime | None] = mapped_column()
    runtime_session_id: Mapped[str | None] = mapped_column(String(100))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    # 实际运行用的模型配置。进指纹的字段（地址、模型名等）和版本锁定的那份相同，开跑前核对过，
    # 通过版本查；超时不进指纹，所以单独记。旧记录为空，不补。
    model_fingerprint: Mapped[str | None] = mapped_column(String(64))
    model_fp_version: Mapped[int | None] = mapped_column()
    model_timeout_seconds: Mapped[int | None] = mapped_column()
    # 调试执行实际用的草稿 revision（普通会话为空）
    draft_revision: Mapped[int | None] = mapped_column()


class ExecutionEvent(IdMixin, Base):
    __tablename__ = "execution_event"
    __table_args__ = (UniqueConstraint("execution_id", "seq"),)
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column()
    event_type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict[str, Any]] = mapped_column()


class ToolCall(IdMixin, Base):
    __tablename__ = "tool_call"
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution.id", ondelete="CASCADE"), index=True)
    tool_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tool_definition.id", ondelete="SET NULL"), index=True)
    server_code: Mapped[str] = mapped_column(String(40), default="")
    tool_name: Mapped[str] = mapped_column(String(200))
    arguments: Mapped[dict[str, Any]] = mapped_column()
    status: Mapped[str] = mapped_column(String(20))
    result: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column()
    approval_decided_by: Mapped[uuid.UUID | None] = mapped_column()
    approval_decided_at: Mapped[datetime | None] = mapped_column()


class ModelCall(IdMixin, Base):
    __tablename__ = "model_call"
    __table_args__ = (Index("ix_model_call_deployment_created", "deployment_id", "created_at"),)
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution.id", ondelete="CASCADE"), index=True)
    deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_deployment.id"))
    model_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cache_read_tokens: Mapped[int] = mapped_column(default=0)
    cache_write_tokens: Mapped[int] = mapped_column(default=0)
    stop_reason: Mapped[str | None] = mapped_column(String(50))
    duration_ms: Mapped[int | None] = mapped_column()
    error_message: Mapped[str | None] = mapped_column(Text)
