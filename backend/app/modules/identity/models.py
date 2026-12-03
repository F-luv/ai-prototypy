import uuid
from datetime import datetime

from sqlalchemy import Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditedMixin, Base


class User(AuditedMixin, Base):
    __tablename__ = "sys_user"
    # 账号不分大小写，防止用 ROOT 冒充 root
    __table_args__ = (Index("uq_sys_user_username_lower", text("lower(username)"), unique=True),)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="active")
    must_change_password: Mapped[bool] = mapped_column(default=False)
    # 临时密码是谁设的；本人改过密码后清空
    password_set_by: Mapped[uuid.UUID | None] = mapped_column()
    # 进过团队就可能有团队数据，离开团队也不会变回 False
    ever_in_team: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    last_login_at: Mapped[datetime | None] = mapped_column()
