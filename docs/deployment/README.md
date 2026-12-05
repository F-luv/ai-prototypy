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
- 代理软件把域名解析成 198.18.x.x 或 fdfe:dcba:: 这类假地址（Fake-IP）时会被拒绝，列成内网也没用。处理方法见下面的“真实模型环境排障”。
- 内网模型用企业自己的证书时，用 `SSL_CERT_FILE` 指定，不能关闭校验。

### 验证真实模型

自动测试只用假模型。真实模型要人工测一遍，用独立环境，不影响演示版。

```sh
scripts/real-model-env.sh up         # 启动，地址 http://127.0.0.1:18090
scripts/real-model-env.sh password   # 看管理员账号和密码
scripts/real-model-env.sh status     # 看状态，什么都不改
scripts/real-model-env.sh stop       # 停止，数据和密码都保留
scripts/real-model-env.sh restart    # 重启，不重新打包，不换密码
```

在另一台电脑上测：

- 需要 Git、较新的 Docker（在 Docker 29、Compose 5.1.4 和 5.8.1 上测过）、Python 3.9 以上。Windows 请在 WSL2 里运行。
- 代码要放在用户目录下，例如 `~/ai-prototypy`。放在 `/tmp` 时，Docker 可能看不到文件。放在 WSL 的 `/mnt/c`、`/mnt/d` 时会拒绝启动，因为保护不了密码文件。
- `.env`、`.env.real-model`、数据库、镜像和数据卷都不用拷，`up` 会在本机重新生成。
- 打包时要能访问 docker.io、ghcr.io、PyPI 和 npm。
- `up` 会先在本机打包两个项目镜像，再启动服务。项目镜像只在本机，不会去网上拉。
- 启动失败时，先看最早的一条报错，解决后再运行 `up`。想重来就先运行 `down --yes`，半成品也能清理。
- 模型只能直连，不走代理。
- 18090 端口被占用时，改 `.env.real-model` 里的 `AAP_BIND`，再运行一次 `up`。

团队、示例加法工具、两个模型、两个 Agent 都已建好，只缺 API Key。请用专门的测试密钥，并在官方后台设好消费上限。不要把密钥写进文件、命令或聊天。

| 步 | 做什么 | 应该看到 |
|---|---|---|
| 1 | 模型中心 → 供应商 → Claude → 编辑，填 API Key，保存 | 只显示末 4 位 |
| 2 | 模型 → Claude 验收 → 测试连接 | “正常”，流式输出和工具调用变绿 |
| 2.1 | Agent 管理 → Claude 验收助手 → 启用 | 状态变成“启用”。新建的 Agent 第一次发布后是停用的，没填 API Key 时启用会被拒绝 |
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

测完清理：供应商页点“清除密钥”，再运行 `scripts/real-model-env.sh down --yes`，最后到官方后台停用测试密钥。`down` 会删掉全部数据和密码，不能恢复。

### 真实模型环境排障

`up`、`restart`、`leak`、`down` 会先确认“这份配置就是这套数据的配置”。对不上就拒绝，什么都不改：不重置数据库密码，不换加密密钥，不删数据。

- **怎么核对**：用配置里的密码登录数据库，再用加密密钥试解每一份已保存的凭据（模型 API Key、工具口令）。
- **核对不了的情况**：还没保存过任何凭据时，只能核对数据库密码。正常 `up` 之后，示例工具的口令就是一份凭据，所以一般都能核对。
- **数据库停着时**：先把数据只读复制一份，在不联网、不开端口的副本上检查，查完删掉。原数据只以只读方式挂载，碰不到。
  - 磁盘要留出数据库两倍大小再多 256MB，不够就拒绝，原数据不动。
  - 数据越多越慢：在固态硬盘上测过，50MB 的数据库约 0.5 秒，1.1GB 约 3 秒。
  - 只给这个验收环境用。正式部署不用这个脚本，也不做这种检查。
- **一次只做一个操作**：同一个项目名的 `up`、`stop`、`restart`、`leak`、`down` 要排队，从检查一直锁到做完。只管得住同一个用户用这个脚本，管不住直接敲 docker 命令。

| 提示 | 意思 | 怎么办 |
|---|---|---|
| 另一个操作正在进行 | 另一个终端正在运行这个脚本 | 等它结束再运行 |
| 磁盘空间不够放检查用的副本 | 停着的数据库要复制一份才能检查 | 清理磁盘，或者先不 `stop`，在运行中直接 `restart` |
| 检查期间数据库被启动了 | 有人在检查时启动了数据库 | 重新运行一次 |
| 已中断 | 按了 Ctrl-C 或进程被结束 | 再运行一次同样的命令。检查用的副本已删，没删掉的下次自动清理 |
| 从别的目录启动的 | 同名环境属于另一个目录 | 回到提示里的目录操作。想搬家见下面 |
| 两个目录已经冲突，服务起不来 | 后启动的目录配置不对 | 运行 `docker compose -p aap-p22-real down`（**不要加 -v**），再从原来的目录 `up` |
| 没有 .env.real-model | 数据还在，配置文件丢了 | 从原来的目录或备份找回，放回来后 `chmod 600` |
| 数据库密码登录不了 | 配置和数据不是一套 | 找回原来的配置文件，不要自己改密码 |
| 加密密钥解不开 | 同上。换过密钥的话，旧的要留在后面，用逗号隔开 | 找回原来的配置文件 |
| 别人也能读 | 配置文件权限太宽 | `chmod 600 .env.real-model` |
| 在 9p / drvfs 磁盘上，或不支持文件权限 | 代码放在 Windows 磁盘上 | 搬到 `~/ai-prototypy`，见下面 |
| 找不回原来的配置 | 已存的 API Key 和数据用不了 | 确认数据不要了，才自己运行 `docker compose -p aap-p22-real down -v`，再 `up`。**会删掉全部数据** |

**搬到另一个目录**，例如从 `/mnt/d/AiProgram/ai-prototypy` 搬到 `~/ai-prototypy`：

```sh
cp /mnt/d/AiProgram/ai-prototypy/.env.real-model ~/ai-prototypy/
chmod 600 ~/ai-prototypy/.env.real-model
docker compose -p aap-p22-real down          # 只删容器。千万不要加 -v，加了会删数据
cd ~/ai-prototypy && scripts/real-model-env.sh up
```

两个目录各有一份配置时，要拷能登录数据库的那份。拷错了会被拒绝，换另一份再试，数据不会坏。
确认新目录能用后，删掉旧目录里的 `.env.real-model`。

**从旧版脚本升级（WSL2）**。旧版指只有 `up`、`password`、`leak`、`down` 的版本。升级不改配置、不改密码、不换密钥、不删数据。

先看现在的环境是从哪个目录启动的：

```sh
docker inspect aap-p22-real-postgres-1 --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}'
```

- 显示 `/home/...`：直接做下面的第 1 到 3 步。
- 显示 `/mnt/d/...`：先按上面的“搬到另一个目录”搬到 `~/ai-prototypy`，再做第 1 到 3 步。新版脚本在 `/mnt/d` 下会拒绝启动。

```sh
# 1. 备份（文件只有自己能读）
cd ~/ai-prototypy
git rev-parse HEAD > ~/aap-before-upgrade.txt                     # 记下升级前的版本
(umask 077; cp .env.real-model ~/aap-env-backup)
(umask 077; docker exec aap-p22-real-postgres-1 pg_dump -U aap -Fc aap > ~/aap-db-backup.dump)
ls -l ~/aap-db-backup.dump                                         # 大小不能是 0

# 2. 更新代码
git status --short                                                 # 应该没有输出
git pull --ff-only origin feature/phase2.2-model-center

# 3. 用新脚本接管
scripts/real-model-env.sh status      # 只看不改，应显示“配置和数据是一套”
scripts/real-model-env.sh up
scripts/real-model-env.sh restart
scripts/real-model-env.sh status
```

最后在页面上看一眼：之前的会话和执行记录都在，模型测试连接正常。

**升级不顺利时怎么退回**：

| 情况 | 怎么办 |
|---|---|
| 新脚本拒绝启动 | 它什么都没改。按提示处理，或者退回旧版本：`git checkout $(cat ~/aap-before-upgrade.txt)`，再运行 `scripts/real-model-env.sh up` |
| 配置文件丢了或被改了 | `cp ~/aap-env-backup ~/ai-prototypy/.env.real-model && chmod 600 ~/ai-prototypy/.env.real-model` |
| 数据真的坏了（测试中没有出现过） | 用备份恢复：`docker exec -i aap-p22-real-postgres-1 pg_restore -U aap -d aap --clean --if-exists < ~/aap-db-backup.dump`，再 `restart` |
| 想回到最新版 | `git checkout feature/phase2.2-model-center` |

确认一切正常后，删掉 `~/aap-env-backup` 和 `~/aap-db-backup.dump`，它们含有密码和加密后的凭据。

**升级到 2.3.1（数据库 0006 → 0007）**：步骤更细，先停任务再备份，回退时代码和数据库一起退。见 [升级到 2.3.1](upgrade-2.3.1.md)。

**升级到 2.3.2（数据库 0007 → 0008）**：多一步检查“启用的 Agent 用着停用的路由”；升级后停用路由不再停掉已发布的 Agent。见 [升级到 2.3.2](upgrade-2.3.2.md)。

**模型连不上。** 页面上的提示会说明原因：

| 提示 | 怎么办 |
|---|---|
| 被代理软件解析成了假地址（Fake-IP） | 让代理软件排除这个域名，见下面 |
| 解析到了内网或敏感地址 | 检查 DNS、hosts 文件和代理 |
| 域名解析失败 | 检查服务器的 DNS 和网络 |
| 接口地址不允许访问 | 主机没写进 `AAP_MODEL_EGRESS_HOSTS` |

看容器里实际解析到了哪里：

```sh
docker exec aap-p22-real-worker-1 python -c "import socket; print({x[4][0] for x in socket.getaddrinfo('api.deepseek.com', 443)})"
```

出现 `198.18.` 或 `fdfe:dcba:` 开头的地址，就是代理的假地址。IPv4、IPv6 里有一个是假的就会拒绝。

Clash / Mihomo 这样改，然后重启代理和 Docker Desktop：

```yaml
dns:
  ipv6: false                # 还有 fdfe:dcba:: 时再加
  fake-ip-filter:
    - "+.deepseek.com"
    - "+.anthropic.com"
```

Docker Desktop 的容器用 Windows 的 DNS，所以要改 Windows 上的代理软件，只改 WSL 里的 `/etc/resolv.conf` 不够。
不要把假地址段加进任何白名单，也不要把公网主机列成内网，这两种都不会生效。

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
