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

## STDIO 工具

只能由运维编辑 `deployment/config/stdio_launchers.yaml`。程序要装在镜像里。改完立即生效。

## 备份和恢复

```sh
scripts/backup.sh                               # 存到 backups/
scripts/restore.sh backups/文件名.dump --yes      # 会覆盖现有数据
```

加密密钥 `AAP_ENCRYPTION_KEYS` 要另外保管。丢了它，已保存的 API Key 就解不开。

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
- 提示 `EGRESS_DENIED`：主机没写进白名单。

## 安全设置

- 程序用普通用户运行，文件系统只读，去掉了全部系统特权。
- 出站白名单由程序检查。要更严格，请在防火墙上再限制一层。
- STDIO 工具和 worker 在同一个容器里，只登记可信的程序。
