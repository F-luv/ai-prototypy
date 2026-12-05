import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Float, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base, IdMixin

PROVIDER_TYPES = ("anthropic", "openai", "deepseek", "openai_compatible", "local")


class ModelProvider(AuditedMixin, Base):
    __tablename__ = "model_provider"
    name: Mapped[str] = mapped_column(String(100), unique=True)
    provider_type: Mapped[str] = mapped_column(String(30))
    # 用哪种接口协议。和供应商分开记，不靠供应商名字判断怎么调用
    api_protocol: Mapped[str] = mapped_column(String(30))
    base_url: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="enabled")
    # 每改一次加 1，只增不减。影响确认凭证绑定它：A 改成 B 再改回 A，旧凭证也不能再用
    revision: Mapped[int] = mapped_column(default=0, server_default="0")


class ModelCredential(AuditedMixin, Base):
    """每个供应商最多一份凭证，只存密文。"""

    __tablename__ = "model_credential"
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_provider.id", ondelete="CASCADE"), unique=True)
    ciphertext: Mapped[str] = mapped_column(Text)
    masked: Mapped[str] = mapped_column(String(20))


class ModelDeployment(AuditedMixin, Base):
    __tablename__ = "model_deployment"
    __table_args__ = (
        UniqueConstraint("provider_id", "model_name"),
        CheckConstraint("scope in ('global','team')", name="ck_model_deployment_scope"),
    )
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_provider.id"))
    name: Mapped[str] = mapped_column(String(100))
    model_name: Mapped[str] = mapped_column(String(200))
    model_type: Mapped[str] = mapped_column(String(30), default="chat")
    # 管理员声明的能力
    capabilities: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="enabled")
    # global 全部团队可用；team 只有 model_grant 里的团队可用。新模型默认 team 且没有团队，也就是谁都不能用
    scope: Mapped[str] = mapped_column(String(20), default="team", server_default="team")
    # 空表示不发送这个参数，用供应商的默认值
    max_output_tokens: Mapped[int | None] = mapped_column()
    temperature: Mapped[float | None] = mapped_column(Float)
    timeout_seconds: Mapped[int | None] = mapped_column()
    last_test_at: Mapped[datetime | None] = mapped_column()
    last_test_ok: Mapped[bool | None] = mapped_column()
    last_test_message: Mapped[str | None] = mapped_column(Text)
    last_test_code: Mapped[str | None] = mapped_column(String(50))
    last_test_latency_ms: Mapped[int | None] = mapped_column()
    # 测试时的配置指纹。和现在的不同，说明改过配置，要重新测试
    last_test_fingerprint: Mapped[str | None] = mapped_column(String(64))
    verified_capabilities: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))
    # 每改一次加 1，只增不减，作用同供应商的 revision
    revision: Mapped[int] = mapped_column(default=0, server_default="0")


class ModelGrant(IdMixin, Base):
    """scope=team 的模型，只有列在这里的团队能用。"""

    __tablename__ = "model_grant"
    __table_args__ = (UniqueConstraint("deployment_id", "team_id"),)
    deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_deployment.id", ondelete="CASCADE"))
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_team.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID | None] = mapped_column()


class ModelRoute(AuditedMixin, Base):
    """Agent 绑定路由而不是具体模型，换模型时不用改 Agent。"""

    __tablename__ = "model_route"
    __table_args__ = (Index("uq_model_route_default", "is_default", unique=True, postgresql_where=text("is_default")),)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_deployment.id"))
    is_default: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default="enabled")
