#!/bin/sh
# 用一套临时的演示环境（项目名 aap-e2e）跑端到端验收，结束后只删除这套临时环境。
set -eu
cd "$(dirname "$0")/.."
export COMPOSE_PROJECT_NAME=aap-e2e COMPOSE_FILE=docker-compose.yml:docker-compose.demo.yml
export POSTGRES_PASSWORD=$(openssl rand -hex 16) REDIS_PASSWORD=$(openssl rand -hex 16)
export AAP_ENCRYPTION_KEYS=$(openssl rand -base64 32 | tr '+/' '-_') AAP_ADMIN_PASSWORD="Aa1-$(openssl rand -hex 8)"
export AAP_BIND=127.0.0.1:18080 AAP_COOKIE_SECURE=false AAP_WORKER_MEMORY=2g AAP_ADMIN_FORCE_CHANGE=true
trap 'docker compose -p aap-e2e down -v >/dev/null 2>&1' EXIT
docker compose up -d --build --wait backend worker frontend fake-llm demo-mcp >/dev/null 2>&1 || { docker compose ps -a; docker compose logs --tail 50; exit 1; }
# 不能 cd：退出时的清理要在项目根目录执行
BASE_URL=http://127.0.0.1:18080 ADMIN_PASSWORD=$AAP_ADMIN_PASSWORD node frontend/e2e/acceptance.mjs "$@"
