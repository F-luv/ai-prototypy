import uuid

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base, IdMixin


class SkillDefinition(AuditedMixin, Base):
    __tablename__ = "skill_definition"
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    scope: Mapped[str] = mapped_column(String(20), default="team")
    status: Mapped[str] = mapped_column(String(20), default="enabled")


class SkillVersion(IdMixin, Base):
    __tablename__ = "skill_version"
    __table_args__ = (UniqueConstraint("skill_id", "version_no"),)
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skill_definition.id", ondelete="CASCADE"))
    version_no: Mapped[int] = mapped_column()
    instructions: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column()


class SkillGrant(IdMixin, Base):
    __tablename__ = "skill_grant"
    __table_args__ = (UniqueConstraint("skill_id", "team_id"),)
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skill_definition.id", ondelete="CASCADE"))
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_team.id", ondelete="CASCADE"))


class AgentSkillBinding(IdMixin, Base):
    __tablename__ = "agent_skill_binding"
    __table_args__ = (UniqueConstraint("agent_id", "skill_id"),)
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_definition.id", ondelete="CASCADE"))
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skill_definition.id"))
