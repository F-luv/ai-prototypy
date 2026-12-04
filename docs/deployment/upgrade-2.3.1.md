# 升级到 2.3.1（WSL2 真实模型验收环境）

适用于用 `scripts/real-model-env.sh` 启动的环境（项目名 `aap-p22-real`），数据库从 0006 升到 0007。

升级会做三件事：重新打包镜像、执行数据库迁移 0007、重启服务。不改配置、不改密码、不换加密密钥、不删数据。
迁移只改 Agent 的状态名（“已发布”改叫“启用”），并加几条数据库检查规则。已发布的版本、凭据、会话、执行记录都不动。

**升级前要知道**

- 第 4 步会停止服务，升级期间用户不能使用，大约几分钟。
- 备份目录里有数据库全部内容和配置文件（含密码和加密后的凭据）。只有你自己能读，确认没问题后要删掉。
- 下面每一步都会显示“成功”或“失败”。看到“失败”就停下，不要继续，按提示处理。

## 升级

```sh
cd ~/ai-prototypy

# 1. 确认现状：代码没有改动，配置和数据是一套
git status --short                     # 应该没有输出
scripts/real-model-env.sh status       # 应显示“配置和数据是一套”

# 2. 新建带时间的备份目录，只有自己能读
B=~/aap-backup-$(date +%Y%m%d-%H%M%S)
(umask 077; mkdir "$B") && echo "备份目录：$B"

# 3. 记下现在的代码版本，备份配置
git rev-parse HEAD > "$B/git-sha.txt" && cat "$B/git-sha.txt"
(umask 077; cp -p .env.real-model "$B/env.real-model") && cmp .env.real-model "$B/env.real-model" && echo "配置备份成功"

# 4. 停止接收新请求，等进行中的任务做完，再停 Worker
docker stop aap-p22-real-frontend-1 aap-p22-real-backend-1
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc \
  "select count(*) from execution where status in ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL')"
#    显示 0 才继续。不是 0，过一分钟再查一次
docker stop aap-p22-real-worker-1

# 5. 备份数据库，并检查备份
(umask 077; docker exec aap-p22-real-postgres-1 pg_dump -U aap -Fc aap > "$B/db.dump") \
  && echo "数据库备份成功" || echo "数据库备份失败，不要继续"
docker exec -i aap-p22-real-postgres-1 pg_restore --list < "$B/db.dump" | grep -c "TABLE DATA public alembic_version"
#    应显示 1：说明备份格式正确、内容完整

# 6. 记下升级前的数据量，升级后对比
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version) as 数据库版本,
  (select count(*) from conversation) as 会话, (select count(*) from message) as 消息,
  (select count(*) from execution) as 执行, (select count(*) from agent_version) as 版本,
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential) as 凭据指纹" | tee "$B/before.txt"

# 7. 更新代码
git fetch origin
git checkout feature/phase2.3-agent-management
git pull --ff-only

# 8. 升级：重新打包镜像，执行迁移 0007，启动全部服务
scripts/real-model-env.sh up
scripts/real-model-env.sh status       # 各服务应是 running healthy
```

## 升级后检查

```sh
# 数据库版本应是 0007；会话、消息、执行、版本数量和凭据指纹应和升级前一样
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)"
cat "$B/before.txt"                    # 对比：只有第一列从 0006 变成 0007

# Agent 状态：原来的“published”都变成了“enabled”，其他不变
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -c "select status, count(*) from agent_definition group by 1"

scripts/real-model-env.sh leak         # 输入 API Key 后 8 位，两个数都应是 0
```

再到页面上看：

1. 原来的两个 Agent 仍是“启用”，历史会话都在，DeepSeek 能正常对话（说明旧凭据还能用）。
2. 执行记录页能看到升级前的记录。
3. 按 2.3.1 报告里的人工验收步骤，试发布、启用、归档、删除保护。

全部正常后，删掉备份目录：`rm -rf "$B"`（里面有密码和加密后的凭据）。

## 回退

只在升级后出现问题、需要回到升级前时做。

**回退会让数据库回到升级前那一刻。** 升级以后新产生的会话、消息、执行记录会没有。第 2 步会先把它们另存一份，不会真的丢。

代码和数据库必须一起回退：只换回旧代码、不恢复数据库，旧代码认不出新的状态值（比如“已归档”）。
不能用 `alembic downgrade` 代替恢复备份：有归档的 Agent 时，它会拒绝回退，因为旧版本表达不了“已归档”。

```sh
cd ~/ai-prototypy
B=~/aap-backup-20261204-153000         # 换成升级时的备份目录

# 1. 停止所有写入：先停页面和接口，等任务做完，再停 Worker（同升级第 4 步）
docker stop aap-p22-real-frontend-1 aap-p22-real-backend-1
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc \
  "select count(*) from execution where status in ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL')"
#    显示 0 才继续
docker stop aap-p22-real-worker-1
docker ps --filter name=aap-p22-real --format '{{.Names}}'
#    应只剩 postgres、redis、demo-mcp。backend、worker 还在运行时，绝对不要做第 3 步

# 2. 把现在的数据库另存一份，升级后新产生的数据都在这里
(umask 077; docker exec aap-p22-real-postgres-1 pg_dump -U aap -Fc aap > "$B/db-after-upgrade.dump") \
  && echo "另存成功" || echo "另存失败，不要继续"

# 3. 恢复升级前的数据库。在一个事务里完成：中途出错就整个撤回，数据库保持原样
docker exec -i aap-p22-real-postgres-1 pg_restore -U aap -d aap --clean --if-exists --single-transaction \
  < "$B/db.dump" && echo "恢复成功" || echo "恢复失败，数据库没有被改动，请保留输出并停下"

# 4. 配置文件被改过时，换回备份
cmp .env.real-model "$B/env.real-model" && echo "配置没变" \
  || (cp -p "$B/env.real-model" .env.real-model && chmod 600 .env.real-model && echo "配置已换回")

# 5. 回到旧代码，用旧代码重新打包并启动
git checkout "$(cat "$B/git-sha.txt")"
scripts/real-model-env.sh up
scripts/real-model-env.sh status

# 6. 检查：数据库版本应是 0006，数据量和凭据指纹和升级前一样
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)"
cat "$B/before.txt"                    # 两行应完全一样
```

- 第 5 步会用旧代码重新打包镜像。旧的镜像层一般还在缓存里；缓存被清过的话，打包要联网下载依赖。
- 回退后代码处在旧版本上（Git 会显示 detached HEAD），这是正常的。以后要再升级，从“升级”第 1 步重新做。
- 恢复失败时，数据库没有被改动，服务也还停着。把输出发给开发人员，不要反复尝试，也不要删任何东西。
- 确认回退后一切正常，再决定 `db-after-upgrade.dump` 里升级后的数据怎么处理。不要直接删掉。

## 这些命令在哪里验证过

在独立的临时数据库里，只用合成数据，按上面的命令演练过一遍：

| 步骤 | 结果 |
|---|---|
| 备份 | 成功，文件只有自己能读（600），能读出目录，含数据库版本表 |
| 升级到 0007，再归档一个 Agent、新建一个 Agent | 成功 |
| 有归档时用 `alembic downgrade` 回退 | 被拒绝，符合设计 |
| 用截断的坏备份恢复 | 失败，数据库一点没变 |
| 用正确的备份恢复 | 成功，数据库版本、Agent 状态、版本内容、凭据密文和升级前完全一样，0007 加的列没了 |

没有在你的 WSL2 环境上操作过，也没有动过真实数据库。
