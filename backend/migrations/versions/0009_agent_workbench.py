"""2.3.3 Agent 开发工作台：Agent 级模型参数、输入变量、开场白、调试版本复用、调试追溯

改了什么（只加列和索引，不改、不删任何已有数据，也不碰 agent_version 的不可变触发器）：
- agent_definition、agent_version：model_params（Agent 级模型参数，只存设置了的）、variables（输入变量定义）、
  opening（开场白，只在界面显示，不发给模型）。默认空，旧版本的行为和升级前完全一样。
- agent_version：config_hash、hash_version（调试版本的有效配置摘要，只有升级后新建的调试版本有，用来复用）、
  source_revision（这个版本是从哪个草稿 revision 生成的，只表示来源）。旧版本都是空的，不补造。
- 同一个 Agent 同一份有效配置只有一个调试版本：部分唯一索引，防并发重复生成。
- conversation.variables：会话开始时填的变量值，整个会话固定。只有本人能看。
- execution.draft_revision：调试执行实际用的草稿 revision（复用调试版本时，它和版本的 source_revision 可以不同）。

回退只在“回退前后行为完全一样、不丢记录”时允许：只要用过任何新功能就拒绝，请用升级前的数据库备份恢复。
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def _json(name: str, default: str) -> sa.Column:
    return sa.Column(name, postgresql.JSONB(), nullable=False, server_default=sa.text(f"'{default}'::jsonb"))


def _count(sql: str) -> int:
    return op.get_bind().scalar(sa.text(sql)) or 0


UNFINISHED = "SELECT count(*) FROM execution WHERE status IN ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL')"


def upgrade() -> None:
    if n := _count(UNFINISHED):
        raise RuntimeError(f"没有升级：还有 {n} 个没结束的任务，请先排空")
    for table in ("agent_definition", "agent_version"):
        op.add_column(table, _json("model_params", "{}"))
        op.add_column(table, _json("variables", "[]"))
        op.add_column(table, sa.Column("opening", sa.Text(), nullable=False, server_default=""))
        op.create_check_constraint(f"ck_{table}_model_params", table, "jsonb_typeof(model_params) = 'object'")
        op.create_check_constraint(f"ck_{table}_variables", table, "jsonb_typeof(variables) = 'array'")
    op.add_column("agent_version", sa.Column("config_hash", sa.String(64), nullable=True))
    op.add_column("agent_version", sa.Column("hash_version", sa.Integer(), nullable=True))
    op.add_column("agent_version", sa.Column("source_revision", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_agent_version_config_hash",
        "agent_version",
        "(config_hash IS NULL) = (hash_version IS NULL) AND (config_hash IS NULL OR kind = 'test')",
    )
    op.create_index(
        "uq_agent_version_test_config",
        "agent_version",
        ["agent_id", "hash_version", "config_hash"],
        unique=True,
        postgresql_where=sa.text("kind = 'test' AND config_hash IS NOT NULL"),
    )
    op.add_column("conversation", _json("variables", "{}"))
    op.create_check_constraint("ck_conversation_variables", "conversation", "jsonb_typeof(variables) = 'object'")
    op.add_column("execution", sa.Column("draft_revision", sa.Integer(), nullable=True))


def downgrade() -> None:
    problems = {
        "还有没结束的任务": UNFINISHED,
        "Agent 草稿设置了模型参数、输入变量或开场白": """
            SELECT count(*) FROM agent_definition
            WHERE model_params <> '{}'::jsonb OR variables <> '[]'::jsonb OR opening <> ''""",
        "升级后生成的版本（回退会丢掉它们的模型参数、变量、开场白或来源记录）": """
            SELECT count(*) FROM agent_version
            WHERE model_params <> '{}'::jsonb OR variables <> '[]'::jsonb OR opening <> ''
               OR config_hash IS NOT NULL OR source_revision IS NOT NULL""",
        "会话填过输入变量": "SELECT count(*) FROM conversation WHERE variables <> '{}'::jsonb",
        "调试执行记了草稿 revision": "SELECT count(*) FROM execution WHERE draft_revision IS NOT NULL",
    }
    found = {k: n for k, sql in problems.items() if (n := _count(sql))}
    if found:
        raise RuntimeError(f"不能回退，回退会改变运行行为或丢失记录：{found}。请用升级前的数据库备份恢复")
    op.drop_column("execution", "draft_revision")
    op.drop_constraint("ck_conversation_variables", "conversation", type_="check")
    op.drop_column("conversation", "variables")
    op.drop_index("uq_agent_version_test_config", table_name="agent_version")
    op.drop_constraint("ck_agent_version_config_hash", "agent_version", type_="check")
    for column in ("source_revision", "hash_version", "config_hash"):
        op.drop_column("agent_version", column)
    for table in ("agent_definition", "agent_version"):
        op.drop_constraint(f"ck_{table}_variables", table, type_="check")
        op.drop_constraint(f"ck_{table}_model_params", table, type_="check")
        for column in ("opening", "variables", "model_params"):
            op.drop_column(table, column)
