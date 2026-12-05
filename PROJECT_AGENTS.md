# 开发规范

写给参与这个项目的人和 AI 助手。

## 不能破的规矩

1. 工具只能通过 `capability/gateway.py` 执行。不要绕过它。
2. Claude Runtime 不开放任何内置工具，`allowed_tools` 必须为空。
3. 思考内容不保存、不发给前端。
4. 密钥只存密文。接口、日志、审计里都不能出现明文。
5. 每个接口都要在后端检查权限。没权限看的东西返回 404，不要暴露它存在。
6. 已发布的 Agent 版本不能改。
7. 取消任务时，底层真的停了才能写 `CANCELLED`。
8. 改表结构必须写 Alembic 迁移。
9. 新的外部地址必须经过 `core/egress.py` 的白名单检查。

10. 团队 ID 不代表权限。能不能访问，要看本人现在是不是成员、团队有没有停用。
11. `identity`、`organization`、`permission`、`audit`、`model` 的表，别的模块不能直接用，只能走 `public.py`。
12. 越权访问用 `Forbidden` 或 `Concealed` 抛出，系统会自动记审计。
13. 改用户角色、账号状态、角色权限之前，先调用 `permission.serialize_grants`。
14. 长连接要定期重新确认权限。
15. 执行记录的返回内容一律经过 `execution/visibility.py`。管理身份不能看内容。
16. 访问模型只能用 `adapters/model_http.py` 创建客户端，不能自己建。Claude 子进程只能连转发口。
17. 给别人看的模型错误只用 `adapters/model_errors.py` 里写死的文字，不能用供应商原文。

## 代码放哪里

- `api.py` 只收发请求，业务写在 `service.py`。
- 接口返回 `schemas.py` 里的类，不直接返回数据库对象。
- 外部系统（模型、MCP）的代码放在 `adapters/`。
- 状态变化一律用 `execution/states.py` 的 `transition`。

## 环境隔离

- 开发和测试环境，必须与演示环境、正式环境分开。
- 测试要用自己的 Compose 项目名、容器、数据库、Redis（或独立的库编号）和镜像标签。
- 不得覆盖演示或正式环境在用的镜像标签。`scripts/acceptance.sh` 默认用 `e2e-local` 标签、不读项目根目录的 `.env`；手动指定 `AAP_VERSION` 时不要用演示或正式环境的标签。
- 没有授权，不得重建、重启或更新已有部署。
- 凡是改变了本机环境的操作，都要如实报告。意外的改动即使已经恢复，也要写进报告。

## 提交之前

运行 README 里的全部测试。没跑过就写“没跑过”。
验收分工：架构、设计和独立源码审查由 ChatGPT 负责；开发、自动化测试、浏览器测试、权限安全、迁移和并发测试由开发侧负责；项目负责人只做本地环境升级、真实模型业务冒烟和体验反馈。能自动化的验收不要写成几十项人工清单交给项目负责人。
改了架构决策，要更新 `docs/adr/`。改了接口，运行 `scripts/gen-api-docs.sh`。
未经允许不要提交或推送 Git。
