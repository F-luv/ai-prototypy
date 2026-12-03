import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base, IdMixin


class Organization(AuditedMixin, Base):
    __tablename__ = "sys_organization"
    # 一套部署只服务一个企业
    __table_args__ = (Index("uq_sys_organization_single", text("(true)"), unique=True),)
    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(50), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")


class Team(AuditedMixin, Base):
    __tablename__ = "sys_team"
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_organization.id"))
    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(50), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="active")


class TeamMember(IdMixin, Base):
    __tablename__ = "sys_team_member"
    __table_args__ = (
        UniqueConstraint("team_id", "user_id"),
        CheckConstraint("member_role in ('lead','member')", name="ck_team_member_role"),
    )
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_team.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_user.id", ondelete="CASCADE"), index=True)
    member_role: Mapped[str] = mapped_column(String(20), default="member")
