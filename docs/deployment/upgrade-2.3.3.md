# 升级到 2.3.3（WSL2 真实模型验收环境）

适用于用 `scripts/real-model-env.sh` 启动的环境（项目名 `aap-p22-real`），数据库从 0008 升到 0009。

步骤和[升级到 2.3.2](upgrade-2.3.2.md)一样：备份 → 停服务 → 备份数据库 → 更新代码 → 升级 → 检查。这里完整写出来，不用两份文档对着看。

## 这次升级改了什么

- **Agent 工作台**：点 Agent 名称或“编辑”，进入一个页面完成配置、调试、发布和启用，不用在抽屉和弹窗之间来回切换。
- **调试接着上次**：回到工作台时接着自己最近的调试会话；草稿没改时复用同一个调试版本。
- **新功能**：Agent 级模型参数（Temperature、最大输出长度）、输入变量、开场白、复制 Agent、收回模型授权前的影响提示。
- **迁移 0009 只加列和索引**，不改已有的版本、会话和执行记录。已有 Agent 的行为和升级前完全一样，不会凭空出现“有未发布的修改”。
- 不改配置、不改密码、不换加密密钥。

## 先看这里

- **看到“失败”“不对”“停止”，或者命令报错，就停下，不要执行下一条。** 保留屏幕输出，发给开发人员。
- 升级期间用户不能使用系统，大约十几分钟。
- 备份目录里有完整的数据库和配置文件，只有你能读。**至少保留到 2.3.3 验收通过、确定不再回退为止。**

## 升级

### 1. 检查当前状态和目标版本

```sh
cd ~/ai-prototypy
git status --short                     # 应该什么都不输出
scripts/real-model-env.sh status       # 应该显示“配置和数据是一套”
TARGET=这里填审查通过的提交SHA           # 开发人员给你，40 个字符
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select version_num from alembic_version"
```

最后一条应该输出 `0008`，不是就停下。

### 2. 备份配置，记下当前版本

```sh
B=~/aap-backup-$(date +%Y%m%d-%H%M%S)
(umask 077; mkdir "$B") && echo "备份目录：$B" || echo "失败：建不了备份目录，停止"
git rev-parse HEAD > "$B/git-sha.txt" && cat "$B/git-sha.txt"
(umask 077; cp -p .env.real-model "$B/env.real-model") && cmp .env.real-model "$B/env.real-model" \
  && echo "配置已备份" || echo "失败：配置没备份上，停止"
```

记下 `$B` 打印的备份目录名，回退时要用。

### 3. 处理没结束的任务，然后停服务

1. 服务还在运行时，在“执行监控”里看有没有没结束的任务。等它们结束，或者取消。
2. 停前端和后端，再确认一次没结束的任务数是 `0`，然后停 Worker（和 2.3.2 的第 4 步一样）。

还有没结束的任务时，迁移 0009 会拒绝执行。

### 4. 备份数据库并检查备份

```sh
(umask 077; docker exec aap-p22-real-postgres-1 pg_dump -U aap -Fc aap > "$B/db.dump") \
  && echo "数据库已备份" || echo "失败：数据库备份出错，停止"
sha256sum "$B/db.dump" | tee "$B/db.dump.sha256"
docker exec -i aap-p22-real-postgres-1 pg_restore --list < "$B/db.dump" | grep -c "TABLE DATA public alembic_version"
```

最后一条应该输出 `1`。

### 5. 记下升级前的行数

```sh
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select count(*) from agent_version_model),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)" | tee "$B/before.txt"
```

第一列应该是 `0008`。

### 6. 更新代码并检查版本

```sh
git fetch origin
git checkout feature/phase2.3-agent-management
git pull --ff-only
[ "$(git rev-parse HEAD)" = "$TARGET" ] && echo "版本正确" || echo "版本不对，停止"
```

### 7. 升级

```sh
scripts/real-model-env.sh up           # 重新打包镜像、执行迁移 0009、启动所有服务
scripts/real-model-env.sh status       # 每个服务都应该是 running healthy
```

`up` 报错就停下，按下面的“回退”处理，或者把输出发给开发人员。

## 升级后检查

```sh
# 第一列应该从 0008 变成 0009，其他和 before.txt 完全一样
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select count(*) from agent_version_model),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)"
cat "$B/before.txt"

# 已有版本的新字段都是空的（输出应该是 0）
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select count(*) from agent_version
  where model_params <> '{}'::jsonb or variables <> '[]'::jsonb or opening <> '' or config_hash is not null"

scripts/real-model-env.sh leak         # 输入 API Key 的后 8 位；两个数字都应该是 0
```

凭据能不能解开，由下面第 1 项真实对话验证。

## 轻量化验收（项目负责人只做这 4 项）

复杂的安全、并发、数据库和版本治理测试都已经由开发侧自动化完成，这里只看真实业务能不能用、好不好用。

1. **升级成功，已有 Agent 正常对话**：用原来的 DeepSeek Agent 在老会话里发一条消息，能正常回答；Agent 列表里没有凭空出现“有未发布的修改”。
2. **在工作台里做一个新 Agent**：Agent 管理 → 新建 Agent → 填名称、编码、选模型 → 进入工作台 → 写提示词、勾选工具 → 在右侧调试 → 点“保存并发布…”，勾“发布后同时启用” → 发布。整个过程不离开这个页面。
3. **改提示词后在同一页面重新调试**：在左边改提示词，在右边直接输入消息，按钮会显示“保存并发送”，发出去就是新的提示词。
4. **用变量做一次真实对话**：在“输入变量和开场白”里加一个变量（比如“城市”），点“插入提示词”，写一句开场白，发布。到 AI 工作台新建会话，先填城市再对话，回答里能用上这个城市。顺便说说使用体验。

## 回退

和 2.3.2 的“回退”一样，**只用备份恢复，不能用 `alembic downgrade`**：

1. 停止所有写入，先保存一份当前数据库。
2. 用 `$B/db.dump` 恢复数据库。
3. 代码切回 `$B/git-sha.txt` 里的提交，重新打包并启动。
4. 检查数据库版本是 `0008`。

只要用过任何新功能（设置过模型参数、变量、开场白，调试过，发布过新版本），0009 都会拒绝 `downgrade`：回退会丢掉这些设置和记录，或者改变运行行为。

## 这些命令在哪里验证过

- **迁移 0009 的升级、拒绝升级、拒绝回退**：自动化测试覆盖，用的是合成数据。
- **备份和恢复命令**：和 2.3.2 一样。
- **这份文档里的步骤**：没有在你的 WSL2 环境上执行过。
