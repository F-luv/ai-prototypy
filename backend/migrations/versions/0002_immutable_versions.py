"""不可变保护：已发布的 Agent 版本、Skill 版本、审计日志不允许修改或删除"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES = {"agent_version": "UPDATE OR DELETE", "audit_log": "UPDATE OR DELETE", "skill_version": "UPDATE"}


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION aap_reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is immutable', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
        END $$;
    """)
    for table, ops in TABLES.items():
        op.execute(
            f"CREATE TRIGGER trg_{table}_immutable BEFORE {ops} ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION aap_reject_change()"
        )


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TRIGGER trg_{table}_immutable ON {table}")
    op.execute("DROP FUNCTION aap_reject_change()")
