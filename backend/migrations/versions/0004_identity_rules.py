"""账号不分大小写唯一；一套部署只能有一个企业"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    dup = op.get_bind().scalars(sa.text("SELECT lower(username) FROM sys_user GROUP BY 1 HAVING count(*) > 1")).all()
    if dup:
        raise RuntimeError(f"有只差大小写的重复账号，请先改名再升级：{', '.join(dup)}")
    orgs = op.get_bind().scalar(sa.text("SELECT count(*) FROM sys_organization"))
    if orgs > 1:
        raise RuntimeError(f"现有 {orgs} 个企业，一套部署只能有一个，请先人工处理再升级")
    op.create_index("uq_sys_user_username_lower", "sys_user", [sa.text("lower(username)")], unique=True)
    op.create_index("uq_sys_organization_single", "sys_organization", [sa.text("(true)")], unique=True)


def downgrade() -> None:
    op.drop_index("uq_sys_organization_single", table_name="sys_organization")
    op.drop_index("uq_sys_user_username_lower", table_name="sys_user")
