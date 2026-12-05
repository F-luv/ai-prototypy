import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base, IdMixin

# Agent 的状态。draft：没发布过；enabled / disabled：能用 / 不能用；archived：不能用、不能改，历史保留；
# deleted：没发布过的草稿被删掉。发布到第几版另外看 current_version_id，和能不能用分开
STATUSES = ("draft", "enabled", "disabled", "archived", "deleted")


class AgentDefinition(AuditedMixin, Base):
    """Agent 定义：可编辑的草稿。发布后运行的是 AgentVersion。"""

    __tablename__ = "agent_definition"
    __table_args__ = (
        CheckConstraint(f"status in {STATUSES}", name="ck_agent_definition_status"),
        CheckConstraint("runtime_type in ('claude','generic')", name="ck_agent_definition_runtime_type"),
        CheckConstraint(
            "permission_policy in ('tool_default','confirm_all','no_tools')",
            name="ck_agent_definition_permission_policy",
        ),
        CheckConstraint(
            "(status in ('draft','deleted')) = (current_version_id is null)",
            name="ck_agent_definition_version_matches_status",
        ),
        CheckConstraint(
            "(status = 'archived') = (archived_at is not null)", name="ck_agent_definition_archived_fields"
        ),
        CheckConstraint("revision >= 0", name="ck_agent_definition_revision"),
    )
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_team.id"), index=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    runtime_type: Mapped[str] = mapped_column(String(20))
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    max_turns: Mapped[int] = mapped_column(default=10)
    permission_policy: Mapped[str] = mapped_column(String(20), default="tool_default")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_version.id", use_alter=True, name="fk_agent_definition_current_version")
    )
    archived_at: Mapped[datetime | None] = mapped_column()
    archived_by: Mapped[uuid.UUID | None] = mapped_column()
    # 草稿每改一次、每发布一次都加 1。保存和发布要带上看到的 revision，对不上说明别人改过
    revision: Mapped[int] = mapped_column(default=0, server_default="0")
    # 2.3.3：Agent 级模型参数（只存设置了的，空表示沿用模型配置）、输入变量定义、开场白（只显示，不发给模型）
    model_params: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))
    variables: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'::jsonb"))
    opening: Mapped[str] = mapped_column(Text, default="", server_default="")


class AgentVersion(IdMixin, Base):
    """不可变快照。数据库触发器禁止修改和删除。kind=test 是草稿测试用的快照。"""

    __tablename__ = "agent_version"
    __table_args__ = (
        Index(
            "uq_agent_version_no",
            "agent_id",
            "version_no",
            unique=True,
            postgresql_where=text("kind = 'published'"),
        ),
        Index(
            "uq_agent_version_test_config",
            "agent_id",
            "hash_version",
            "config_hash",
            unique=True,
            postgresql_where=text("kind = 'test' AND config_hash IS NOT NULL"),
        ),
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_definition.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="published")
    version_no: Mapped[int] = mapped_column(default=0)
    runtime_type: Mapped[str] = mapped_column(String(20))
    model_route_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_route.id"))
    system_prompt: Mapped[str] = mapped_column(Text)
    max_turns: Mapped[int] = mapped_column()
    permission_policy: Mapped[str] = mapped_column(String(20))
    tools: Mapped[list[Any]] = mapped_column()
    skills: Mapped[list[Any]] = mapped_column()
    release_note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column()
    model_params: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))
    variables: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'::jsonb"))
    opening: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 调试版本的有效配置摘要和算法版本：同一份有效配置复用同一个调试版本。升级前的版本是空的，不复用
    config_hash: Mapped[str | None] = mapped_column(String(64))
    hash_version: Mapped[int | None] = mapped_column()
    # 这个版本是从哪个草稿 revision 生成的。只表示来源：复用调试版本时，实际用的 revision 记在执行记录上
    source_revision: Mapped[int | None] = mapped_column()


class AgentVersionModel(Base):
    """版本锁定的模型。每个版本一行，只能插入，数据库触发器禁止修改和删除。

    state=pinned：锁定了模型和行为指纹，运行前核对；unresolvable：迁移时查不到模型，不能执行。
    source：publish 发布时、test 调试时、migration 升级时按当时的路由补记（不是当初发布时的配置）。
    config 是不含密钥的配置副本，包括显示名和当时的超时，只用于展示和追溯。"""

    __tablename__ = "agent_version_model"
    __table_args__ = (
        CheckConstraint("source in ('publish','test','migration')", name="ck_agent_version_model_source"),
        CheckConstraint("state in ('pinned','unresolvable')", name="ck_agent_version_model_state"),
        CheckConstraint(
            "(state = 'pinned') = (deployment_id is not null and fingerprint is not null)",
            name="ck_agent_version_model_pinned",
        ),
    )
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_version.id"), primary_key=True)
    deployment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("model_deployment.id"), index=True)
    route_id: Mapped[uuid.UUID | None] = mapped_column()
    source: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(20))
    fp_version: Mapped[int] = mapped_column()
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class AgentModelBinding(IdMixin, Base):
    __tablename__ = "agent_model_binding"
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_definition.id", ondelete="CASCADE"), unique=True)
    model_route_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_route.id"))


class AgentToolBinding(IdMixin, Base):
    __tablename__ = "agent_tool_binding"
    __table_args__ = (UniqueConstraint("agent_id", "tool_id"),)
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_definition.id", ondelete="CASCADE"))
    tool_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tool_definition.id"))


class AgentGrant(IdMixin, Base):
    """哪些团队可以使用这个 Agent。归属团队天然可用，不需要记录。"""

    __tablename__ = "agent_grant"
    __table_args__ = (UniqueConstraint("agent_id", "team_id"),)
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_definition.id", ondelete="CASCADE"))
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_team.id", ondelete="CASCADE"))
