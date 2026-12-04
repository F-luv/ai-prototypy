"""Agent 生命周期：发布、启停、归档分开

已有数据：
- 状态 published（已发布、可用）改名为 enabled。升级前能用的 Agent，升级后仍然能用
- draft、disabled、deleted 不变
- 加上数据库约束：状态、运行时、权限策略只能取规定的值；有没有线上版本要和状态对得上
- 不碰 agent_version 的数据和它的不可变触发器

升级前先检查已有数据。有不认识的值或互相矛盾的记录，就停下并说明，不会猜着改。
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

T = "agent_definition"
STATUSES = "('draft','enabled','disabled','archived','deleted')"
CHECKS = {
    "ck_agent_definition_status": f"status in {STATUSES}",
    "ck_agent_definition_runtime_type": "runtime_type in ('claude','generic')",
    "ck_agent_definition_permission_policy": "permission_policy in ('tool_default','confirm_all','no_tools')",
    # 草稿和已删除的没有线上版本；启用、停用、归档的一定有
    "ck_agent_definition_version_matches_status": ("(status in ('draft','deleted')) = (current_version_id is null)"),
    "ck_agent_definition_archived_fields": "(status = 'archived') = (archived_at is not null)",
}


def _count(sql: str) -> int:
    return op.get_bind().scalar(sa.text(sql)) or 0


def upgrade() -> None:
    problems = {
        "状态不认识": "SELECT count(*) FROM agent_definition "
        "WHERE status not in ('draft','published','disabled','deleted')",
        "运行时不认识": "SELECT count(*) FROM agent_definition WHERE runtime_type not in ('claude','generic')",
        "权限策略不认识": "SELECT count(*) FROM agent_definition "
        "WHERE permission_policy not in ('tool_default','confirm_all','no_tools')",
        "发布过却标成草稿或已删除": "SELECT count(*) FROM agent_definition "
        "WHERE status in ('draft','deleted') and current_version_id is not null",
        "可用或停用却没有线上版本": "SELECT count(*) FROM agent_definition "
        "WHERE status in ('published','disabled') and current_version_id is null",
    }
    found = {k: n for k, sql in problems.items() if (n := _count(sql))}
    if found:
        raise RuntimeError(f"agent_definition 里有不能自动处理的数据，没有升级：{found}。请先人工确认")
    op.add_column(T, sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(T, sa.Column("archived_by", sa.UUID(), nullable=True))
    op.execute("UPDATE agent_definition SET status = 'enabled' WHERE status = 'published'")
    for name, cond in CHECKS.items():
        op.create_check_constraint(name, T, cond)


def downgrade() -> None:
    n = _count("SELECT count(*) FROM agent_definition WHERE status = 'archived'")
    if n:
        # 旧版本没有归档。改成停用会丢掉“已归档”的含义，以后一启用就又能用了
        raise RuntimeError(f"有 {n} 个已归档的 Agent，旧版本表达不了归档。请先确认处理方式，再回退")
    for name in CHECKS:
        op.drop_constraint(name, T, type_="check")
    op.execute("UPDATE agent_definition SET status = 'published' WHERE status = 'enabled'")
    op.drop_column(T, "archived_by")
    op.drop_column(T, "archived_at")
