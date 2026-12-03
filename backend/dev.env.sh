# 本地开发和测试用的环境变量：source dev.env.sh。密钥每次随机生成，不落库到仓库。
export AAP_ENVIRONMENT=development
export AAP_DATABASE_URL="${AAP_DATABASE_URL:-postgresql+asyncpg://aap:dev-only@127.0.0.1:55432/aap}"
export AAP_REDIS_URL="${AAP_REDIS_URL:-redis://127.0.0.1:56379/0}"
export AAP_ENCRYPTION_KEYS="${AAP_ENCRYPTION_KEYS:-$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')}"
export AAP_COOKIE_SECURE=false
export AAP_CLAUDE_DATA_DIR="${AAP_CLAUDE_DATA_DIR:-/tmp/aap-claude}"
export AAP_STDIO_LAUNCHERS_FILE="${AAP_STDIO_LAUNCHERS_FILE:-$PWD/../deployment/config/stdio_launchers.yaml}"
