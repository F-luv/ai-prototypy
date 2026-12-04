"""模型中心：接口协议、模型参数、团队授权、测试结果

已有数据：
- 协议按供应商类型补上
- 已有模型都是“全部团队可用”，和升级前一样。以后新建的模型默认没有授权
- 以前的测试结果保留，但没有配置指纹，会显示“需要重新测试”
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_provider", sa.Column("api_protocol", sa.String(30), nullable=True))
    op.execute("""
        UPDATE model_provider SET api_protocol =
            CASE WHEN provider_type = 'anthropic' THEN 'anthropic_messages' ELSE 'openai_chat' END
    """)
    op.alter_column("model_provider", "api_protocol", nullable=False)
    d = "model_deployment"
    op.add_column(d, sa.Column("scope", sa.String(20), server_default="global", nullable=False))
    op.alter_column(d, "scope", server_default="team")
    op.create_check_constraint("ck_model_deployment_scope", d, "scope in ('global','team')")
    op.add_column(d, sa.Column("max_output_tokens", sa.Integer(), nullable=True))
    op.add_column(d, sa.Column("temperature", sa.Float(), nullable=True))
    op.add_column(d, sa.Column("timeout_seconds", sa.Integer(), nullable=True))
    op.add_column(d, sa.Column("last_test_code", sa.String(50), nullable=True))
    op.add_column(d, sa.Column("last_test_latency_ms", sa.Integer(), nullable=True))
    op.add_column(d, sa.Column("last_test_fingerprint", sa.String(64), nullable=True))
    op.add_column(
        d,
        sa.Column("verified_capabilities", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
    )
    op.create_table(
        "model_grant",
        sa.Column("deployment_id", sa.UUID(), nullable=False),
        sa.Column("team_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["deployment_id"], ["model_deployment.id"], name="fk_model_grant_deployment_id", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["team_id"], ["sys_team.id"], name="fk_model_grant_team_id", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_model_grant"),
        sa.UniqueConstraint("deployment_id", "team_id", name="uq_model_grant_deployment_id_team_id"),
    )


def downgrade() -> None:
    n = op.get_bind().scalar(sa.text("SELECT count(*) FROM model_deployment WHERE scope = 'team'"))
    if n:
        # 旧版本没有团队授权，直接回退会让这些模型对所有团队开放。停用的也算：回退后一启用就开放了
        raise RuntimeError(f"有 {n} 个模型（含停用的）没有授权给全部团队。请先确认能不能改成全部团队可用，再回退")
    op.drop_table("model_grant")
    op.drop_constraint("ck_model_deployment_scope", "model_deployment", type_="check")
    for c in (
        "verified_capabilities", "last_test_fingerprint", "last_test_latency_ms", "last_test_code",
        "timeout_seconds", "temperature", "max_output_tokens", "scope",
    ):  # fmt: skip
        op.drop_column("model_deployment", c)
    op.drop_column("model_provider", "api_protocol")
