import uuid
from typing import Any

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base, IdMixin


class ToolDefinition(AuditedMixin, Base):
    __tablename__ = "tool_definition"
    __table_args__ = (UniqueConstraint("server_id", "tool_name"),)
    server_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mcp_server.id", ondelete="CASCADE"))
    tool_name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    input_schema: Mapped[dict[str, Any]] = mapped_column()
    output_schema: Mapped[dict[str, Any] | None] = mapped_column()
    # 新发现的工具默认停用，由管理员确认后再启用。
    enabled: Mapped[bool] = mapped_column(default=False)
    permission_policy: Mapped[str] = mapped_column(String(20), default="allow")
    scope: Mapped[str] = mapped_column(String(20), default="team")
    available: Mapped[bool] = mapped_column(default=True)


class ToolPermission(IdMixin, Base):
    """scope=team 的工具，只有列在这里的团队能用。"""

    __tablename__ = "tool_permission"
    __table_args__ = (UniqueConstraint("tool_id", "team_id"),)
    tool_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tool_definition.id", ondelete="CASCADE"))
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sys_team.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID | None] = mapped_column()
