#!/bin/sh
# 备份数据库到 backups/。加密密钥在 .env 里，请另外保管。
set -eu
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
f="backups/aap-$(date +%Y%m%d-%H%M%S).dump"
docker compose exec -T postgres pg_dump -U aap -Fc aap > "$f.tmp"
mv "$f.tmp" "$f"
echo "已备份到 $f"
