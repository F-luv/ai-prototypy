#!/bin/sh
# 端到端验收：用一套临时的演示环境跑，结束后只删除这套临时环境（这次创建的容器、网络和数据卷）。
# 用法（在项目根目录）：
#   scripts/acceptance.sh [截图目录]               基础 16 条。项目名 aap-e2e，端口 18080
#   scripts/acceptance.sh --governance [截图目录]  2.3.2 版本治理专项：先跑基础 16 条准备数据，再跑 19 项。
#                                                 项目名 aap-e2e-governance，端口 18081，可以和上面同时跑
#   scripts/acceptance.sh --workbench [截图目录]   2.3.3 Agent 工作台专项：先跑基础 16 条准备数据，再跑工作台专项，
#                                                 并实际测量关键路径的点击次数。项目名 aap-e2e-workbench，端口 18082
# 隔离：镜像默认打 e2e-local 标签；不读项目根目录的 .env，密码和密钥每次随机生成；只用合成数据、假模型和假密钥。
# 同名项目已经有容器、网络或数据卷（不是这次创建的），或者镜像标签正被别的环境使用，直接拒绝，不覆盖也不清理。
# 不做全局的镜像、数据卷清理；构建出的 e2e-local 镜像留着，要删请手动 docker rmi。
set -eu
cd "$(dirname "$0")/.."
SUITE=base PROJECT=aap-e2e PORT=18080
case "${1:-}" in
  --governance) SUITE=governance PROJECT=aap-e2e-governance PORT=18081; shift ;;
  --workbench) SUITE=workbench PROJECT=aap-e2e-workbench PORT=18082; shift ;;
esac
SHOTS=${1:-}
export COMPOSE_PROJECT_NAME=$PROJECT COMPOSE_FILE=docker-compose.yml:docker-compose.demo.yml COMPOSE_DISABLE_ENV_FILE=1
export AAP_VERSION=${AAP_VERSION:-e2e-local}

label="label=com.docker.compose.project=$PROJECT"
if [ -n "$(docker ps -aq --filter "$label")$(docker volume ls -q --filter "$label")$(docker network ls -q --filter "$label")" ]; then
  echo "已经有 Compose 项目 $PROJECT 的容器、数据卷或网络，不是这次创建的。为免误删，拒绝运行；请先确认它们的来历再手动处理。" >&2
  exit 1
fi
for image in backend frontend; do
  users=$(docker ps -a --filter "ancestor=ai-agent-platform/$image:$AAP_VERSION" --format '{{.Label "com.docker.compose.project"}}' | sort -u | grep -vx "$PROJECT" || true)
  if [ -n "$users" ]; then
    echo "镜像标签 ai-agent-platform/$image:$AAP_VERSION 正被其他环境（${users}）使用，拒绝覆盖。请换一个 AAP_VERSION。" >&2
    exit 1
  fi
done

export POSTGRES_PASSWORD=$(openssl rand -hex 16) REDIS_PASSWORD=$(openssl rand -hex 16)
export AAP_ENCRYPTION_KEYS=$(openssl rand -base64 32 | tr '+/' '-_') AAP_ADMIN_PASSWORD="Aa1-$(openssl rand -hex 8)"
export AAP_BIND=127.0.0.1:$PORT AAP_COOKIE_SECURE=false AAP_WORKER_MEMORY=2g AAP_ADMIN_FORCE_CHANGE=true
STARTED=$(date +%s)
# 上面已确认这个项目原来什么都没有，所以退出时删掉的都是这次创建的
trap 'docker compose -p "$PROJECT" down -v >/dev/null 2>&1' EXIT
docker compose -p "$PROJECT" up -d --build --wait backend worker frontend fake-llm demo-mcp >/dev/null 2>&1 || { docker compose -p "$PROJECT" ps -a; docker compose -p "$PROJECT" logs --tail 50; exit 1; }
[ -z "$SHOTS" ] || mkdir -p "$SHOTS"
# 不能 cd：退出时的清理要在项目根目录执行
BASE_URL=http://127.0.0.1:$PORT ADMIN_PASSWORD=$AAP_ADMIN_PASSWORD node frontend/e2e/acceptance.mjs ${SHOTS:+"$SHOTS"}
if [ "$SUITE" != base ]; then
  # 专项脚本要直接查或改临时数据库：把这次创建的数据库容器编号交给脚本，脚本再核对一遍
  BASE_URL=http://127.0.0.1:$PORT E2E_COMPOSE_PROJECT=$PROJECT E2E_STARTED=$STARTED \
    E2E_DB_CONTAINER=$(docker compose -p "$PROJECT" ps -q postgres) node "frontend/e2e/$SUITE.mjs" ${SHOTS:+"$SHOTS"}
fi
