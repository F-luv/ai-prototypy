import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base, IdMixin


class AgentDefinition(AuditedMixin, Base):
    """Agent 定义：可编辑的草稿。发布后运行的是 AgentVersion。"""

    __tablename__ = "agent_definition"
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
