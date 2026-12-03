#!/bin/sh
# 生成 .env，所有密钥都是随机的。已有 .env 时不会覆盖。
set -eu
cd "$(dirname "$0")/.."
[ -e .env ] && { echo ".env 已存在，没有改动"; exit 1; }
rand() { openssl rand -hex 24; }
umask 077
key=$(openssl rand -base64 32 | tr '+/' '-_')
admin="Aa1-$(openssl rand -hex 8)"
sed -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(rand)|" \
    -e "s|^REDIS_PASSWORD=.*|REDIS_PASSWORD=$(rand)|" \
    -e "s|^AAP_ENCRYPTION_KEYS=.*|AAP_ENCRYPTION_KEYS=$key|" \
    -e "s|^AAP_ADMIN_PASSWORD=.*|AAP_ADMIN_PASSWORD=$admin|" .env.example > .env
echo "已生成 .env（只有你能读）。管理员初始密码在 AAP_ADMIN_PASSWORD 一行。"
