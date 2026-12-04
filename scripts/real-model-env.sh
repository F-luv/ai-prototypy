#!/bin/bash
# 真实模型验收环境。独立的项目名、镜像标签、数据库和端口，不碰演示环境，也不读 .env。
#   up        启动，并建好团队、模型、路由和 Agent（不含 API Key）
#   password  显示管理员账号和密码
#   leak      检查日志和数据库里有没有 API Key 原文
#   down      删除整套环境、数据、镜像和本地密钥
set -euo pipefail
cd "$(dirname "$0")/.."
ENV_FILE=.env.real-model
PROJECT=aap-p22-real
TAG=p22-real

dc() {
  # 清掉外面的同名变量，只用 ENV_FILE
  env -u COMPOSE_FILE -u COMPOSE_PROJECT_NAME $(compgen -e | grep -E '^(AAP_|POSTGRES_|REDIS_)' | sed 's/^/-u /') \
    docker compose --env-file "$ENV_FILE" -p "$PROJECT" -f docker-compose.yml -f docker-compose.realmodel.yml "$@"
}
need_env() { [ -f "$ENV_FILE" ] || { echo "还没有启动过，请先运行：scripts/real-model-env.sh up"; exit 1; }; }
value() { sed -n "s/^$1=//p" "$ENV_FILE"; }

case "${1:-}" in
up)
  for tool in docker openssl python3; do
    command -v "$tool" >/dev/null || { echo "缺少 $tool，请先安装"; exit 1; }
  done
  docker info >/dev/null 2>&1 || { echo "Docker 没有启动"; exit 1; }
  if [ ! -f "$ENV_FILE" ]; then
    (umask 077; cat > "$ENV_FILE" <<END
POSTGRES_PASSWORD=$(openssl rand -hex 24)
REDIS_PASSWORD=$(openssl rand -hex 24)
AAP_ENCRYPTION_KEYS=$(openssl rand -base64 32 | tr '+/' '-_')
AAP_ADMIN_PASSWORD=Aa1-$(openssl rand -hex 8)
AAP_ADMIN_FORCE_CHANGE=false
AAP_COOKIE_SECURE=false
AAP_BIND=127.0.0.1:18090
AAP_VERSION=$TAG
AAP_WORKER_MEMORY=2g
AAP_WORKER_CONCURRENCY=2
END
    )
  fi
  # 先打包再启动。migrate、worker、demo-mcp 和 backend 共用一个镜像，没打包好就启动会去网上拉，然后失败
  dc build backend frontend
  dc up -d --no-build --wait backend worker frontend demo-mcp
  URL=http://$(value AAP_BIND)
  AAP_ADMIN_PASSWORD=$(value AAP_ADMIN_PASSWORD) python3 devtools/seed_real_model.py "$URL"
  echo "已启动：$URL"
  ;;
password)
  need_env
  echo "地址 http://$(value AAP_BIND)"
  echo "账号 admin"
  echo "密码 $(value AAP_ADMIN_PASSWORD)"
  ;;
leak)
  need_env
  read -rsp "输入 API Key 的后 8 位（不会显示）：" part; echo
  [ ${#part} -eq 8 ] || { echo "要正好 8 位"; exit 1; }
  # 先取出内容再搜，取不出来就直接报错，不会误报 0
  all_logs=$(dc logs --no-color 2>&1)
  all_data=$(dc exec -T postgres pg_dump -U aap --inserts aap)
  [ -n "$all_logs" ] && [ -n "$all_data" ] || { echo "没有取到内容"; exit 1; }
  logs=$(grep -cF -f <(printf '%s\n' "$part") <<<"$all_logs" || true)
  data=$(grep -cF -f <(printf '%s\n' "$part") <<<"$all_data" || true)
  echo "日志里找到 $logs 处，数据库里找到 $data 处。都是 0 才对"
  [ "$logs" = 0 ] && [ "$data" = 0 ]
  ;;
down)
  need_env
  dc down -v
  # 启动失败时镜像可能还没打包出来，有才删
  for image in "ai-agent-platform/backend:$TAG" "ai-agent-platform/frontend:$TAG"; do
    if docker image inspect "$image" >/dev/null 2>&1; then docker image rm "$image"; fi
  done
  rm "$ENV_FILE"
  echo "已删除。请到 Claude 和 DeepSeek 后台把测试用的 API Key 也停用"
  ;;
*) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
