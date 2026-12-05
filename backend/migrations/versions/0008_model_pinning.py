"""已发布版本锁定模型；草稿编辑冲突保护；执行记录追溯模型配置

改了什么：
- 新表 agent_version_model：每个版本锁定的模型、行为指纹和不含密钥的配置副本。只能插入，触发器禁止改和删。
  每个新版本在事务提交时必须已经有这一行（延迟检查的约束触发器）。
- 已有的版本按“迁移这一刻路由指向的模型”补记，来源标为 migration，不当作当初发布时的配置。
  查不到模型的标为 unresolvable，不能执行，不猜别的模型。
- agent_definition.revision：草稿编辑冲突保护。model_provider、model_deployment 的 revision：影响确认凭证用。
- execution 加三列：实际用的行为指纹、算法版本、请求等待超时。旧记录留空。
- 不改、不删任何已有的 agent_version 行，也不碰它的不可变触发器。

升级后，已发布版本不再看路由是否停用。为了不让原来用不了的 Agent 悄悄恢复，升级前先检查：
- 还有没结束的任务：拒绝，请先排空。
- 有“启用”的 Agent，线上版本用的路由已经停用：拒绝，请先停用这些 Agent，或者启用路由。

回退只在“回退前后运行行为完全一样、不丢安全记录”时允许，否则拒绝，请用升级前的数据库备份恢复。
"""

import hashlib
import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

EXEC_COLUMNS = ("model_fingerprint", "model_fp_version", "model_timeout_seconds")


def _fingerprint_v1(row) -> str:
    """和 app/modules/model/fingerprint.py 第 1 版完全一样。迁移不引用业务代码，以后改业务代码不影响这里。"""
    config = {
        "fp_version": 1,
        "deployment_id": str(row.deployment_id),
        "provider_id": str(row.provider_id),
        "provider_type": row.provider_type,
        "api_protocol": row.api_protocol,
        "base_url": row.base_url,
        "model_name": row.model_name,
        "model_type": row.model_type,
        "max_output_tokens": row.max_output_tokens,
        "temperature": row.temperature,
    }
    text = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _count(sql: str) -> int:
    return op.get_bind().scalar(sa.text(sql)) or 0


# 每个版本和它的路由现在指向的模型。路由、模型、供应商任何一层查不到，后面的列就是空的
VERSIONS = """
SELECT v.id AS version_id, v.model_route_id AS route_id, r.code AS route_code, r.status AS route_status,
       d.id AS deployment_id, d.name AS deployment_name, d.model_name, d.model_type, d.max_output_tokens,
       d.temperature, d.timeout_seconds, p.id AS provider_id, p.name AS provider_name, p.provider_type,
       p.api_protocol, p.base_url
FROM agent_version v
LEFT JOIN model_route r ON r.id = v.model_route_id
LEFT JOIN model_deployment d ON d.id = r.deployment_id
LEFT JOIN model_provider p ON p.id = d.provider_id
"""


def upgrade() -> None:
    problems = {
        "还有没结束的任务，请先排空": "SELECT count(*) FROM execution WHERE status IN ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL')",
        "有启用的 Agent，线上版本用的路由已经停用。升级后它会恢复可用，请先停用这些 Agent 或启用路由": """
            SELECT count(*) FROM agent_definition a
            JOIN agent_version v ON v.id = a.current_version_id
            JOIN model_route r ON r.id = v.model_route_id
            WHERE a.status = 'enabled' AND r.status <> 'enabled'""",
    }
    found = {k: n for k, sql in problems.items() if (n := _count(sql))}
    if found:
        raise RuntimeError(f"没有升级：{found}")

    op.add_column("agent_definition", sa.Column("revision", sa.Integer(), nullable=False, server_default="0"))
    op.create_check_constraint("ck_agent_definition_revision", "agent_definition", "revision >= 0")
    for table in ("model_provider", "model_deployment"):
        op.add_column(table, sa.Column("revision", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("execution", sa.Column("model_fingerprint", sa.String(64), nullable=True))
    op.add_column("execution", sa.Column("model_fp_version", sa.Integer(), nullable=True))
    op.add_column("execution", sa.Column("model_timeout_seconds", sa.Integer(), nullable=True))

    op.create_table(
        "agent_version_model",
        sa.Column("version_id", sa.UUID(), sa.ForeignKey("agent_version.id"), primary_key=True),
        sa.Column("deployment_id", sa.UUID(), sa.ForeignKey("model_deployment.id"), nullable=True),
        sa.Column("route_id", sa.UUID(), nullable=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("fp_version", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=True),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("source in ('publish','test','migration')", name="ck_agent_version_model_source"),
        sa.CheckConstraint("state in ('pinned','unresolvable')", name="ck_agent_version_model_state"),
        sa.CheckConstraint(
            "(state = 'pinned') = (deployment_id is not null and fingerprint is not null)",
            name="ck_agent_version_model_pinned",
        ),
    )
    op.create_index("ix_agent_version_model_deployment_id", "agent_version_model", ["deployment_id"])

    # 补记已有版本。只插入新表，不碰 agent_version
    bind = op.get_bind()
    table = sa.table(
        "agent_version_model",
        sa.column("version_id"), sa.column("deployment_id"), sa.column("route_id"), sa.column("source"),
        sa.column("state"), sa.column("fp_version"), sa.column("fingerprint"),
        sa.column("config", postgresql.JSONB()),
    )  # fmt: skip
    rows = []
    for v in bind.execute(sa.text(VERSIONS)):
        ok = v.deployment_id is not None and v.provider_id is not None
        config = {"route_code": v.route_code, "note": "升级时按当时的路由记录，不是当初发布时的配置"}
        if ok:
            config |= {
                "deployment_name": v.deployment_name, "provider_name": v.provider_name,
                "provider_type": v.provider_type, "api_protocol": v.api_protocol, "base_url": v.base_url,
                "model_name": v.model_name, "model_type": v.model_type,
                "max_output_tokens": v.max_output_tokens, "temperature": v.temperature,
                "timeout_seconds": v.timeout_seconds,
            }  # fmt: skip
        rows.append({
            "version_id": v.version_id, "deployment_id": v.deployment_id if ok else None, "route_id": v.route_id,
            "source": "migration", "state": "pinned" if ok else "unresolvable", "fp_version": 1,
            "fingerprint": _fingerprint_v1(v) if ok else None, "config": config,
        })  # fmt: skip
    if rows:
        op.bulk_insert(table, rows)

    # 锁定记录只能插入
    op.execute(
        "CREATE TRIGGER trg_agent_version_model_immutable BEFORE UPDATE OR DELETE ON agent_version_model "
        "FOR EACH ROW EXECUTE FUNCTION aap_reject_change()"
    )
    # 每个新版本在事务提交时必须有锁定记录：哪段代码忘了写，数据库直接挡住
    op.execute("""
        CREATE FUNCTION aap_require_version_model() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM agent_version_model WHERE version_id = NEW.id) THEN
                RAISE EXCEPTION 'agent_version % has no model pin', NEW.id USING ERRCODE = 'restrict_violation';
            END IF;
            RETURN NULL;
        END $$""")
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_agent_version_has_model AFTER INSERT ON agent_version "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION aap_require_version_model()"
    )


def downgrade() -> None:
    # 回退后版本又跟着路由走、执行记录少了追溯信息。只有不改变任何行为、不丢安全记录时才允许
    problems = {
        "还有没结束的任务": "SELECT count(*) FROM execution WHERE status IN ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL')",
        "升级后发布或调试过的版本（回退会丢掉它们锁定的模型）": """
            SELECT count(*) FROM agent_version_model WHERE source <> 'migration'""",
        "升级后运行过的任务（回退会丢掉它们的模型追溯）": """
            SELECT count(*) FROM execution WHERE model_fingerprint IS NOT NULL""",
        "不能执行的版本（回退后会重新跟着路由运行）": """
            SELECT count(*) FROM agent_version_model WHERE state = 'unresolvable'""",
        "锁定的模型和路由现在指向的不一样": """
            SELECT count(*) FROM agent_version_model m JOIN agent_version v ON v.id = m.version_id
            JOIN model_route r ON r.id = v.model_route_id WHERE r.deployment_id <> m.deployment_id""",
        # 启用、停用、归档的都算：回退后又看路由，启用的会停下，停用的不能再启用。保守起见一律拒绝
        "Agent 的线上版本用着停用的路由（回退后启用的会停下、停用的不能再启用）": """
            SELECT count(*) FROM agent_definition a JOIN agent_version v ON v.id = a.current_version_id
            JOIN model_route r ON r.id = v.model_route_id WHERE r.status <> 'enabled'""",
    }
    found = {k: n for k, sql in problems.items() if (n := _count(sql))}
    # 模型配置改过：锁定时的指纹和现在的不一样
    changed = 0
    for v in op.get_bind().execute(sa.text(VERSIONS + " JOIN agent_version_model m ON m.version_id = v.id")):
        pinned = op.get_bind().scalar(
            sa.text("SELECT fingerprint FROM agent_version_model WHERE version_id = :v"), {"v": v.version_id}
        )
        if v.deployment_id is None or _fingerprint_v1(v) != pinned:
            changed += 1
    if changed:
        found["模型配置在锁定后改过"] = changed
    if found:
        raise RuntimeError(f"不能回退，回退会改变运行行为或丢失记录：{found}。请用升级前的数据库备份恢复")
    op.execute("DROP TRIGGER trg_agent_version_has_model ON agent_version")
    op.execute("DROP FUNCTION aap_require_version_model()")
    op.execute("DROP TRIGGER trg_agent_version_model_immutable ON agent_version_model")
    op.drop_table("agent_version_model")
    for column in EXEC_COLUMNS:
        op.drop_column("execution", column)
    for table in ("model_provider", "model_deployment"):
        op.drop_column(table, "revision")
    op.drop_constraint("ck_agent_definition_revision", "agent_definition", type_="check")
    op.drop_column("agent_definition", "revision")
