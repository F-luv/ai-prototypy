"""补上两个互相引用的外键（自动生成不会包含 use_alter 外键）"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_foreign_key(
        "fk_agent_definition_current_version", "agent_definition", "agent_version", ["current_version_id"], ["id"]
    )
    op.create_foreign_key("fk_message_execution", "message", "execution", ["execution_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint("fk_message_execution", "message", type_="foreignkey")
    op.drop_constraint("fk_agent_definition_current_version", "agent_definition", type_="foreignkey")
