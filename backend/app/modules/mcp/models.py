from datetime import datetime

from sqlalchemy import CheckConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base


class McpServer(AuditedMixin, Base):
    __tablename__ = "mcp_server"
    __table_args__ = (
        CheckConstraint(
            "(transport='streamable_http' and url is not null and launcher_key is null) or "
            "(transport='stdio' and launcher_key is not null and url is null)",
            name="ck_mcp_server_transport",
        ),
    )
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    transport: Mapped[str] = mapped_column(String(20))
    url: Mapped[str | None] = mapped_column(String(500))
    # STDIO 只能引用运维写在配置文件里的启动项，接口不接受命令行。
    launcher_key: Mapped[str | None] = mapped_column(String(50))
    auth_type: Mapped[str] = mapped_column(String(20), default="none")
    auth_header: Mapped[str | None] = mapped_column(String(100))
    auth_ciphertext: Mapped[str | None] = mapped_column(Text)
    auth_masked: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="enabled")
    health: Mapped[str] = mapped_column(String(20), default="unknown")
    health_message: Mapped[str | None] = mapped_column(Text)
    last_checked_at: Mapped[datetime | None] = mapped_column()
