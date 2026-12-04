# 升级到 2.3.1（WSL2 真实模型验收环境）

适用于用 `scripts/real-model-env.sh` 启动的环境（项目名 `aap-p22-real`），数据库从 0006 升到 0007。

升级会做三件事：重新打包镜像、执行数据库迁移 0007、重启服务。不改配置、不改密码、不换加密密钥、不删数据。
迁移只改 Agent 的状态名（“已发布”改叫“启用”），并加几条数据库检查规则。已发布的版本、凭据、会话、执行记录都不动。

## 先看这几条

- **出现“失败”“不对”“停止”字样，或者命令报错，就停下，不要执行下一条。** 保留屏幕输出，发给开发人员。
  这时候什么都别删，也别反复重试。
- 升级期间用户不能使用，大约十几分钟。最好提前通知大家。
- 备份目录里有数据库全部内容和配置文件（含密码和加密后的凭据）。只有你自己能读。
- **备份至少保留到 2.3.1 验收通过、并且确定不再回退以后。** 本文不提供删除备份的命令，到时候请核对完整目录名，只删那一个目录。

## 升级

### 1. 确认现状和目标版本

```sh
cd ~/ai-prototypy
git status --short                     # 应该没有输出
scripts/real-model-env.sh status       # 应显示“配置和数据是一套”
TARGET=填审查通过的提交SHA              # 由开发人员告诉你，40 位
```

### 2. 新建备份目录，记下现在的版本，备份配置

```sh
B=~/aap-backup-$(date +%Y%m%d-%H%M%S)
(umask 077; mkdir "$B") && echo "备份目录：$B" || echo "失败：建不了备份目录，停止"
git rev-parse HEAD > "$B/git-sha.txt" && cat "$B/git-sha.txt"
(umask 077; cp -p .env.real-model "$B/env.real-model") && cmp .env.real-model "$B/env.real-model" \
  && echo "配置备份成功" || echo "失败：配置没备份好，停止"
```

把 `$B` 显示的目录名抄下来，回退时要用。

### 3. 处理还没结束的任务（服务还开着时做）

```sh
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -c \
  "select id, status, start_time from execution
   where status in ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL') order by created_at"
```

没有任何行，就直接做第 4 步。有的话按状态处理：

| 状态 | 怎么办 |
|---|---|
| 排队中（`PENDING`、`QUEUED`） | 一般几秒内会开始运行。等一会再查 |
| 运行中（`RUNNING`） | 先等它做完。等了几分钟还在跑，就用管理员账号打开“执行记录”，点这条记录，再点“取消执行” |
| 等待确认（`WAITING_APPROVAL`） | 在等用户确认工具调用。让发起人在会话里确认或拒绝；联系不上就由管理员在“执行记录”里点“取消执行” |
| 点了取消还在 | 再等一分钟。底层确认停止后，会变成“已取消”；确认不了会变成失败（`CANCEL_UNCONFIRMED`）。两种都算结束 |

**不要手动改数据库里的任务状态，也不要在还有任务运行时停 Worker。**

### 4. 停止接收新请求，再确认一次没有任务

```sh
docker stop aap-p22-real-frontend-1 aap-p22-real-backend-1
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc \
  "select count(*) from execution where status in ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL')"
```

- 显示 `0`：停 Worker，然后做第 5 步：

  ```sh
  docker stop aap-p22-real-worker-1
  ```

- 不是 `0`：说明停服务前又有人发了消息。先把服务开回来，回到第 3 步处理：

  ```sh
  docker start aap-p22-real-backend-1 aap-p22-real-frontend-1
  ```

### 5. 备份数据库，并检查

```sh
(umask 077; docker exec aap-p22-real-postgres-1 pg_dump -U aap -Fc aap > "$B/db.dump") \
  && echo "数据库备份成功" || echo "失败：数据库备份出错，停止"
docker exec -i aap-p22-real-postgres-1 pg_restore --list < "$B/db.dump" | grep -c "TABLE DATA public alembic_version"
```

第二条应显示 `1`。不是 `1` 就停止。

这一步只能说明**备份文件格式对、目录能读出来、包含数据库版本表**，不能证明每一行数据都完整。
所以下一步还要记下数据量，升级后对比。

### 6. 记下升级前的数据量

```sh
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)" | tee "$B/before.txt"
```

第一列应是 `0006`。

### 7. 更新代码，核对版本

```sh
git fetch origin
git checkout feature/phase2.3-agent-management
git pull --ff-only
[ "$(git rev-parse HEAD)" = "$TARGET" ] && echo "版本正确" || echo "版本不对，停止"
```

### 8. 升级

```sh
scripts/real-model-env.sh up           # 重新打包镜像，执行迁移 0007，启动全部服务
scripts/real-model-env.sh status       # 各服务应是 running healthy
```

`up` 报错时停止，按下面的“回退”处理，或者把输出发给开发人员。

## 升级后检查

```sh
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)"
cat "$B/before.txt"
```

两行对比：只有第一列从 `0006` 变成 `0007`，其余应完全一样。

```sh
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -c "select status, count(*) from agent_definition group by 1"
scripts/real-model-env.sh leak         # 输入 API Key 后 8 位，两个数都应是 0
```

第一条：原来的 `published` 都变成了 `enabled`，其他状态不变。

再到页面上看：

1. 原来的两个 Agent 仍是“启用”，历史会话都在，DeepSeek 能正常对话（说明旧凭据还能用）。
2. 执行记录页能看到升级前的记录。
3. 按 [2.3.1 验收记录](../acceptance/phase-2.3.1.md) 里的人工验收项逐条试。

## 回退

只在升级后出现问题、需要回到升级前时做。

**回退会让数据库回到升级前那一刻。** 升级以后新产生的会话、消息、执行记录会没有。第 2 步会先把它们另存一份，不会真的丢。

- 代码和数据库必须一起回退。只换回旧代码、不恢复数据库的话，旧代码认不出新的状态值（比如“已归档”）。
- 不能用 `alembic downgrade` 代替恢复备份。有归档的 Agent 时，它会拒绝回退，因为旧版本表达不了“已归档”。

### 1. 找到备份目录，确认里面东西齐全

```sh
cd ~/ai-prototypy
B=~/aap-backup-20261204-153000         # 换成升级时抄下的目录名
[ -s "$B/db.dump" ] && [ -s "$B/git-sha.txt" ] && [ -s "$B/env.real-model" ] && [ -s "$B/before.txt" ] \
  && echo "备份目录正确" || echo "备份目录不对，停止"
```

### 2. 停止所有写入

先按“升级”第 3、4 步处理完还没结束的任务，再停 Worker。然后确认：

```sh
docker ps --filter name=aap-p22-real --format '{{.Names}}'
```

应只剩 postgres、redis、demo-mcp。**backend、worker 还在运行时，绝对不要做第 4 步。**

### 3. 把现在的数据库另存一份

升级后新产生的数据都在这一份里。

```sh
(umask 077; docker exec aap-p22-real-postgres-1 pg_dump -U aap -Fc aap > "$B/db-after-upgrade.dump") \
  && echo "另存成功" || echo "失败：另存出错，停止"
```

### 4. 恢复升级前的数据库

整个恢复在一个事务里完成：中途出错就全部撤回，数据库保持原样。

```sh
docker exec -i aap-p22-real-postgres-1 pg_restore -U aap -d aap --clean --if-exists --single-transaction \
  < "$B/db.dump" && echo "恢复成功" || echo "失败：恢复出错，数据库没有被改动，停止"
```

恢复失败时，数据库没有被改动，服务也还停着。把输出发给开发人员，不要反复尝试，也不要删任何东西。

### 5. 配置文件被改过时，换回备份

```sh
cmp .env.real-model "$B/env.real-model" && echo "配置没变" \
  || (cp -p "$B/env.real-model" .env.real-model && chmod 600 .env.real-model && echo "配置已换回")
```

### 6. 回到旧代码，重新打包并启动

```sh
git checkout "$(cat "$B/git-sha.txt")"
scripts/real-model-env.sh up
scripts/real-model-env.sh status
```

- 这一步会用旧代码重新打包镜像。旧的镜像层一般还在缓存里；缓存被清过的话，打包要联网下载依赖。
- 回退后 Git 会显示 detached HEAD，这是正常的。以后要再升级，从“升级”第 1 步重新做。

### 7. 检查版本和数据

```sh
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)"
cat "$B/before.txt"
```

两行应完全一样，第一列是 `0006`，和旧代码一致。

确认回退后一切正常，再决定 `db-after-upgrade.dump` 里升级后的数据怎么处理。不要直接删掉。

## 这些命令在哪里验证过

在独立的临时数据库里，只用合成数据，按上面的备份和恢复命令演练过一遍：

| 步骤 | 结果 |
|---|---|
| 备份 | 成功。文件只有自己能读（权限 600），能读出目录，含数据库版本表 |
| 升级到 0007，再归档一个 Agent、新建一个 Agent | 成功 |
| 有归档时用 `alembic downgrade` 回退 | 被拒绝，符合设计 |
| 用截断的坏备份恢复 | 失败，数据库一点没变 |
| 用正确的备份恢复 | 成功。数据库版本、Agent 状态、版本内容、凭据密文和升级前完全一样，0007 加的列没了 |

没有在你的 WSL2 环境上操作过，也没有动过真实数据库。
