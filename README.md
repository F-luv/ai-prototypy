# AI Agent Platform V0.1

给企业团队用的 AI Agent 平台，部署在自己的服务器上。
平台负责管理 Agent、模型、工具、权限和执行记录。专业能力以后通过 MCP 接入。

## 进度

2.1 身份、组织与权限已验收。2.2 模型中心条件验收，Claude 真实模型验收延期。详见 [进度](docs/PROGRESS.md)。

## 5 分钟看效果（不需要真实密钥）

需要 Docker 和 Docker Compose。

```sh
scripts/init-env.sh        # 生成 .env，密钥都是随机的
# 本机用 http 访问时，把 .env 里的 AAP_COOKIE_SECURE 改成 false
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d --build
```

打开 http://127.0.0.1:8080 。账号 `admin`，密码是 `.env` 里的 `AAP_ADMIN_PASSWORD`。

演示环境带一个假模型和一个示例工具：

| 要填的内容 | 值 |
|---|---|
| Claude 接口地址 | `http://fake-llm:9000` |
| DeepSeek 接口地址 | `http://fake-llm:9000/v1` |
| API Key | 随便填，不含 `bad` 就行 |
| MCP 地址 | `http://demo-mcp:9100/mcp` |
| MCP 认证 | Bearer Token，`demo-token-for-local-only` |

对话里输入 `add 20 22` 会调用工具，输入 `slow` 可以测试停止。

## 正式部署

见 [docs/deployment/README.md](docs/deployment/README.md)。

## 本地开发

```sh
docker compose -f docker-compose.dev.yml up -d     # 数据库和 Redis
cd backend && uv sync && . ./dev.env.sh
uv run alembic upgrade head
AAP_ADMIN_PASSWORD='换成你的密码' uv run python -m app.bootstrap
uv run uvicorn app.main:app --reload               # 接口，文档在 /api/docs
uv run python -m app.worker                        # 另开终端，同样先 . ./dev.env.sh
cd frontend && npm ci && npm run dev               # 页面：http://127.0.0.1:5173
```

接口在 http://127.0.0.1:8000 ，页面会自动转发到它。

`dev.env.sh` 每次会随机生成加密密钥。接口和 Worker 必须用同一个，所以在两个终端里先运行：

```sh
export AAP_ENCRYPTION_KEYS='同一个密钥'   # 生成：openssl rand -base64 32 | tr '+/' '-_'
```

## 测试

```sh
cd backend && uv run ruff check . && uv run pytest
cd frontend && npm run type-check && npm run lint && npm test && npm run build
npx playwright install chromium     # 第一次需要，在 frontend 里运行
scripts/acceptance.sh               # 真实浏览器走完 16 条验收，用完自动清理
scripts/acceptance.sh --governance  # 再加 2.3.2 版本治理专项 19 项，用独立的临时环境
scripts/acceptance.sh --workbench   # 再加 2.3.3 Agent 工作台专项，并实际测量关键路径的点击次数
```

部署脚本的测试，在项目目录运行：

```sh
backend/.venv/bin/pytest -c /dev/null deployment/tests                      # 快速测试
AAP_DEPLOY_TESTS=1 backend/.venv/bin/pytest -c /dev/null deployment/tests   # 真用 Docker，约 4 分钟
```

真用 Docker 的测试会建一套独立环境，测完删除，期间不要动其他容器。

测试不需要真实的模型密钥。

## 文档

[架构](docs/architecture/README.md) · [数据库](docs/database/README.md) · [接口](docs/api/README.md) · [部署](docs/deployment/README.md) · [架构决策](docs/adr/) · [进度](docs/PROGRESS.md) · [开发规范](PROJECT_AGENTS.md)
