#!/bin/sh
# 用备份覆盖当前数据库：scripts/restore.sh backups/xxx.dump --yes
set -eu
cd "$(dirname "$0")/.."
[ "${2:-}" = "--yes" ] || { echo "这会覆盖现有数据。确认后运行：$0 备份文件 --yes"; exit 1; }
[ -s "$1" ] || { echo "备份文件不存在或为空"; exit 1; }
docker compose stop backend worker
docker compose exec -T postgres pg_restore -U aap -d aap --clean --if-exists --single-transaction < "$1"
docker compose up -d
echo "已恢复"
