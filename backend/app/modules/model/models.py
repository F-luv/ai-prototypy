import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base

PROVIDER_TYPES = ("anthropic", "openai", "deepseek", "openai_compatible", "local")


class ModelProvider(AuditedMixin, Base):
    __tablename__ = "model_provider"
    name: Mapped[str] = mapped_column(String(100), unique=True)
    provider_type: Mapped[str] = mapped_column(String(30))
    base_url: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="enabled")


class ModelCredential(AuditedMixin, Base):
    """每个供应商最多一份凭证，只存密文。"""

    __tablename__ = "model_credential"
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_provider.id", ondelete="CASCADE"), unique=True)
    ciphertext: Mapped[str] = mapped_column(Text)
    masked: Mapped[str] = mapped_column(String(20))


class ModelDeployment(AuditedMixin, Base):
    __tablename__ = "model_deployment"
    __table_args__ = (UniqueConstraint("provider_id", "model_name"),)
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_provider.id"))
    name: Mapped[str] = mapped_column(String(100))
    model_name: Mapped[str] = mapped_column(String(200))
    model_type: Mapped[str] = mapped_column(String(30), default="chat")
    capabilities: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="enabled")
    last_test_at: Mapped[datetime | None] = mapped_column()
    last_test_ok: Mapped[bool | None] = mapped_column()
    last_test_message: Mapped[str | None] = mapped_column(Text)


class ModelRoute(AuditedMixin, Base):
    """Agent 绑定路由而不是具体模型，换模型时不用改 Agent。"""

    __tablename__ = "model_route"
    __table_args__ = (Index("uq_model_route_default", "is_default", unique=True, postgresql_where=text("is_default")),)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_deployment.id"))
    is_default: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default="enabled")
