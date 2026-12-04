# 部署

## 首次部署

1. `scripts/init-env.sh` 生成 `.env`。
2. 检查 `.env`：模型和 MCP 的主机要写进出站白名单。
3. `docker compose up -d --build`
4. 用 `.env` 里的管理员密码登录，按提示修改密码。
5. 清空 `.env` 里的 `AAP_ADMIN_PASSWORD`。

默认只有本机能访问。正式使用时，在前面加一个 HTTPS 反向代理，并关闭它对 `/api/` 的缓冲。
反向代理会让审计里的 IP 变成代理的地址，见 [进度](../PROGRESS.md) 的“技术债务”。

## 服务

| 服务 | 作用 |
|---|---|
| frontend | 页面，唯一对外的端口 |
| backend | 接口 |
| worker | 运行 Agent。可以多开：`docker compose up -d --scale worker=3` |
| migrate | 升级数据库、创建管理员，运行完就退出 |
| postgres / redis | 数据，不通外网，不对外开放 |

多台机器运行 worker 时，`claudedata` 要用共享存储。否则 Claude 会改用文字历史继续对话。

## 可以调的设置

都写在 `.env` 里，改完运行 `docker compose up -d` 生效。每项的说明和默认值见 `.env.example`。

| 想改什么 | 变量 |
|---|---|
| 对外地址和端口 | `AAP_BIND` |
| 模型多久没有新内容算超时、测试连接最多多久 | `AAP_MODEL_TIMEOUT_SECONDS`、`AAP_MODEL_TEST_TIMEOUT_SECONDS` |
| 一次任务最多运行多久 | `AAP_EXECUTION_TIMEOUT_SECONDS` |
| 一次工具调用最多等多久（最大 300） | `AAP_TOOL_TIMEOUT_SECONDS` |
| 等用户确认多久 | `AAP_APPROVAL_TIMEOUT_SECONDS` |
| 停止任务最多等多久 | `AAP_CANCEL_GRACE_SECONDS`、`AAP_WORKER_STOP_GRACE` |
| Worker 失联多久算失败 | `AAP_WORKER_LEASE_SECONDS` |
| 实时消息保留多久 | `AAP_STREAM_TTL_SECONDS` |
| 登录有效期 | `AAP_SESSION_TTL_SECONDS` |
| 密码错误锁定 | `AAP_LOGIN_MAX_FAILURES`、`AAP_LOGIN_LOCK_SECONDS` |
| 防多来源猜密码、防一个来源试很多账号 | `AAP_LOGIN_ACCOUNT_MAX_FAILURES`、`AAP_LOGIN_SOURCE_MAX_ACCOUNTS` |
| 工具结果长度 | `AAP_MAX_TOOL_RESULT_CHARS` |
| 同时运行几个任务、内存上限 | `AAP_WORKER_CONCURRENCY`、`AAP_WORKER_MEMORY` |

数值超出范围时，服务会拒绝启动，并在日志里写明是哪一项。
一次任务的总时间包含等工具和等确认的时间。
容器内部的端口（8000、8080、5432、6379）不对外，不需要改。

## 模型地址

只有运维能改这些清单，页面上改不了：

| 变量 | 作用 |
|---|---|
| `AAP_MODEL_EGRESS_HOSTS` | 能连的模型主机 |
| `AAP_MODEL_INTERNAL_HOSTS` | 其中允许解析到内网的主机 |
| `AAP_ALLOW_INSECURE_HTTP_HOSTS` | 其中允许用 http 的内网主机，也算允许内网 |

- 内网模型建议写成“主机:端口”，这样同一台机器的其他端口连不上。
- 云厂商的元数据地址和链路本地地址（169.254.x.x）任何时候都不能连。
- **升级到 0006 前**：用 https 的内网模型，要先加进 `AAP_MODEL_INTERNAL_HOSTS`，否则会提示“接口地址不允许访问”。
- 服务器上的代理软件如果把域名解析成 198.18.x.x 这类假地址，也会被拒绝。请让服务器直连，不要为了省事把公网主机列成内网。
- 内网模型用企业自己的证书时，用 `SSL_CERT_FILE` 指定，不能关闭校验。

### 验证真实模型

自动测试只用假模型。真实模型要人工测一遍，用独立环境，不影响演示版。

```sh
scripts/real-model-env.sh up         # 启动，地址 http://127.0.0.1:18090
scripts/real-model-env.sh password   # 看管理员账号和密码
```

在另一台电脑上测：

- 需要 Git、较新的 Docker（在 Docker 29、Compose 5.1.4 和 5.8.1 上测过）、openssl、python3。Windows 请在 WSL2 里运行。
- 代码要放在用户目录下。放在 `/tmp` 时，Docker 可能看不到文件，示例工具会启动失败。
- `.env`、`.env.real-model`、数据库、镜像和数据卷都不用拷，`up` 会在本机重新生成。
- 打包时要能访问 docker.io、ghcr.io、PyPI 和 npm。
- `up` 会先在本机打包两个项目镜像，再启动服务。项目镜像只在本机，不会去网上拉。
- 启动失败时，先看最早的一条报错，解决后再运行 `up`。想重来就先运行 `down`，半成品也能清理。
- 模型只能直连，不走代理。代理软件把域名解析成 198.18.x.x 时会被拒绝。
- 18090 端口被占用时，改 `.env.real-model` 里的 `AAP_BIND`，再运行一次 `up`。

团队、示例加法工具、两个模型、两个 Agent 都已建好，只缺 API Key。请用专门的测试密钥，并在官方后台设好消费上限。不要把密钥写进文件、命令或聊天。

| 步 | 做什么 | 应该看到 |
|---|---|---|
| 1 | 模型中心 → 供应商 → Claude → 编辑，填 API Key，保存 | 只显示末 4 位 |
| 2 | 模型 → Claude 验收 → 测试连接 | “正常”，流式输出和工具调用变绿 |
| 3 | AI 工作台 → Claude 验收助手，发“你好” | 文字逐步出现 |
| 4 | 同一会话发“我上一句说了什么” | 答得出“你好” |
| 5 | 发“用工具算 20 加 22” | 右边出现 add 成功，答案 42 |
| 6 | 发“从 1 数到 300”，中途点停止 | 显示“执行已停止” |
| 7 | DeepSeek 重复 1 到 6 | 同上 |
| 8 | 把 Claude 的密钥改成错的，再测试，然后改回来 | “密钥无效（401）” |
| 9 | 执行监控里看记录；系统管理 → 审计日志 | 有模型、工具和 Token，没有密钥 |
| 10 | 运行 `scripts/real-model-env.sh leak`，Claude 和 DeepSeek 各查一次 | 都是 0 处 |

第 3 步成功，就证明 Claude SDK 经过了转发口，因为它没有别的路可走。
模型名对不上时（提示模型不存在），在模型页点编辑，改成官方文档里的名字。有执行记录后要新建模型。

从头配置一个模型：添加供应商 → 添加模型并选授权团队 → 测试连接 → 加路由 → 建 Agent → 发布。

测完清理：供应商页点“清除密钥”，再运行 `scripts/real-model-env.sh down`，最后到官方后台停用测试密钥。

## STDIO 工具

只能由运维编辑 `deployment/config/stdio_launchers.yaml`。程序要装在镜像里。改完立即生效。

## 备份和恢复

```sh
scripts/backup.sh                               # 存到 backups/
scripts/restore.sh backups/文件名.dump --yes      # 会覆盖现有数据
```

加密密钥 `AAP_ENCRYPTION_KEYS` 要另外保管，不要和数据库备份放在一起。
丢了它，已保存的 API Key 就解不开，只能全部重新填写。两样同时泄露，API Key 就等于泄露。

## 更新

```sh
scripts/backup.sh
git pull
docker compose up -d --build
```

正在运行的任务会标记为失败，用户可以点“重新执行”。

## 换加密密钥

把新密钥写在最前面，旧的留在后面，用逗号隔开，然后重启。旧的 API Key 仍能用，重新保存后就改用新密钥。

## 出问题时

- `docker compose ps` 看哪个服务不正常。
- `docker compose logs worker`。页面报错里的 `trace_id` 可以用来搜日志。
- 提示 `EGRESS_DENIED`：主机没写进白名单，或解析到了没开放的内网地址。

## 安全设置

- 程序用普通用户运行，文件系统只读，去掉了全部系统特权。
- 出站白名单由程序检查。要更严格，请在防火墙上再限制一层。
- STDIO 工具和 worker 在同一个容器里，只登记可信的程序。
