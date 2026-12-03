"""临时密码由谁设置、是否进过团队

已有账号：
- 现在在团队里、审计里有入队记录、或有过会话的，算进过团队
- 还没改临时密码的，设置人取最近一次重置的操作者，没有重置过就取创建人
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sys_user", sa.Column("password_set_by", sa.UUID(), nullable=True))
    op.add_column("sys_user", sa.Column("ever_in_team", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.execute("""
        UPDATE sys_user u SET ever_in_team = true
        WHERE EXISTS (SELECT 1 FROM sys_team_member m WHERE m.user_id = u.id)
           OR EXISTS (SELECT 1 FROM conversation c WHERE c.user_id = u.id)
           OR EXISTS (SELECT 1 FROM audit_log a
                      WHERE a.action = 'team.put_member' AND a.detail->>'user' = u.id::text)
    """)
    op.execute("""
        UPDATE sys_user u SET password_set_by = coalesce(
            (SELECT a.user_id FROM audit_log a
             WHERE a.action = 'user.reset_password' AND a.resource_id = u.id::text
             ORDER BY a.created_at DESC LIMIT 1),
            u.created_by)
        WHERE u.must_change_password
    """)


def downgrade() -> None:
    op.drop_column("sys_user", "ever_in_team")
    op.drop_column("sys_user", "password_set_by")
