# 升级到 2.3.2（WSL2 真实模型验收环境）

适用于用 `scripts/real-model-env.sh` 启动的环境（项目名 `aap-p22-real`），数据库从 0007 升到 0008。

步骤和[升级到 2.3.1](upgrade-2.3.1.md)一样：备份 → 停服务 → 备份数据库 → 更新代码 → 升级 → 检查。
下面只写不一样的地方，有变化的步骤完整写出来，不用两份文档对着看。

## 这次升级改了什么

- **每个已发布版本锁定发布时的模型。** 以后版本一直用自己锁定的模型，路由换成别的模型不影响它。
  - 已有的版本，按升级这一刻路由指向的模型锁定，标为“升级时记录”。
  - 所以升级前后，每个 Agent 用的模型完全一样。
- **停用路由不再让已发布的 Agent 停下。**
  - 路由现在只决定草稿、新发布和调试用哪个模型。
  - 要停用已发布的 Agent，请停用 Agent、模型或供应商。
- **改模型名称、类型、温度、最大输出长度，或供应商的接口地址，会先要求确认。** 确认后，锁定了旧配置的版本会拒绝新的执行，直到重新发布。
- **Agent 编辑页保存和发布时，会检查草稿是不是已经被别人改过。**
- 不改配置、不改密码、不换加密密钥，不改已有的版本、会话和执行记录。

## 先看这里

- **看到“失败”“不对”“停止”，或者命令报错，就停下，不要执行下一条。** 保留屏幕输出，发给开发人员。
- 升级期间用户不能使用系统，大约十几分钟。
- 备份目录里有完整的数据库和配置文件，只有你能读。**至少保留到 2.3.2 验收通过、确定不再回退为止。**

## 升级

### 1. 检查当前状态和目标版本

```sh
cd ~/ai-prototypy
git status --short                     # 应该什么都不输出
scripts/real-model-env.sh status       # 应该显示“配置和数据是一套”
TARGET=这里填审查通过的提交SHA           # 开发人员给你，40 个字符
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select version_num from alembic_version"
```

最后一条应该输出 `0007`，不是就停下。

### 2. 处理“启用的 Agent 用着停用的路由”（2.3.2 新增）

现在这种 Agent 用不了。升级后不再看路由，它会自己恢复可用。
所以只要有这种情况，升级就会拒绝执行。先查一下：

```sh
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -c \
  "select a.code, a.name, r.code as route from agent_definition a
   join agent_version v on v.id = a.current_version_id join model_route r on r.id = v.model_route_id
   where a.status = 'enabled' and r.status <> 'enabled'"
```

- 没有返回任何行：直接做第 3 步。
- 有返回：在管理页面逐个决定：
  - 不想让它用：先停用这个 Agent。
  - 想让它用：启用那条路由。
  - 处理完再查一次，没有返回行才继续。

### 3. 备份配置，记下当前版本

```sh
B=~/aap-backup-$(date +%Y%m%d-%H%M%S)
(umask 077; mkdir "$B") && echo "备份目录：$B" || echo "失败：建不了备份目录，停止"
git rev-parse HEAD > "$B/git-sha.txt" && cat "$B/git-sha.txt"
(umask 077; cp -p .env.real-model "$B/env.real-model") && cmp .env.real-model "$B/env.real-model" \
  && echo "配置已备份" || echo "失败：配置没备份上，停止"
```

记下 `$B` 打印的备份目录名，回退时要用。

### 4. 处理没结束的任务，然后停服务

和[升级到 2.3.1](upgrade-2.3.1.md)的第 3、4 步一样：

1. 服务还在运行时，查有没有没结束的任务。等它们结束，或者在“执行记录”里取消。
2. 停前端和后端。
3. 再查一次，没结束的任务数应该是 `0`。
4. 停 Worker。

还有没结束的任务时，升级也会拒绝执行。

### 5. 备份数据库并检查备份

```sh
(umask 077; docker exec aap-p22-real-postgres-1 pg_dump -U aap -Fc aap > "$B/db.dump") \
  && echo "数据库已备份" || echo "失败：数据库备份出错，停止"
docker exec -i aap-p22-real-postgres-1 pg_restore --list < "$B/db.dump" | grep -c "TABLE DATA public alembic_version"
```

第二条应该输出 `1`。

这只能说明备份文件格式对、目录能读、包含数据库版本表，证明不了每一行都完整，所以下一步记行数。

### 6. 记下升级前的行数

```sh
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)" | tee "$B/before.txt"
```

第一列应该是 `0007`。

### 7. 更新代码并检查版本

```sh
git fetch origin
git checkout feature/phase2.3-agent-management
git pull --ff-only
[ "$(git rev-parse HEAD)" = "$TARGET" ] && echo "版本正确" || echo "版本不对，停止"
```

### 8. 升级

```sh
scripts/real-model-env.sh up           # 重新打包镜像、执行迁移 0008、启动所有服务
scripts/real-model-env.sh status       # 每个服务都应该是 running healthy
```

`up` 报错就停下，按下面的“回退”处理，或者把输出发给开发人员。

## 升级后检查

```sh
# 数据库版本应该是 0008；会话、消息、执行、版本数和密钥指纹应该和 before.txt 一样
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -tAc "select
  (select version_num from alembic_version),
  (select count(*) from conversation), (select count(*) from message),
  (select count(*) from execution), (select count(*) from agent_version),
  (select md5(string_agg(ciphertext, ',' order by id)) from model_credential)"
cat "$B/before.txt"

# 每个版本都应该有锁定记录，全部是“升级时记录”，没有“不能执行”的
docker exec aap-p22-real-postgres-1 psql -U aap -d aap -c \
  "select source, state, count(*) from agent_version_model group by 1, 2"

scripts/real-model-env.sh leak         # 输入 API Key 的后 8 位；两个数字都应该是 0
```

对比两行：只有第一列从 `0007` 变成 `0008`，其他完全一样。

锁定记录的查询应该只有一行 `migration | pinned`，数量等于第一条查询里的版本数。

## 人工验收

1. **老数据**：原来的两个 Agent 还是“启用”，历史记录都在，DeepSeek 能正常对话。
2. **版本记录**：打开“版本记录”，每个版本都显示锁定的模型，标着“升级时记录”。
3. **换路由不影响已发布版本**：
   1. 再加一个 DeepSeek 模型，把路由指向它。
   2. 在老会话里发消息，执行详情里还是原来的模型。
   3. Agent 列表显示“有未发布的修改”。
   4. 发布后再发消息，用的是新模型。
   5. 做完把路由改回去。
4. **停用路由不影响已发布版本**：
   1. 停用路由，已发布的 Agent 还能对话。
   2. 停用模型，对话被拒绝。
   3. 做完把两个都启用回来。
5. **改模型配置要确认**：
   1. 改模型的温度，弹窗列出受影响的 Agent，并说明确认后这些版本会拒绝新的执行，直到重新发布。
   2. 点“先不改”，什么都没变。
   3. 再改一次并确认。旧版本不能对话了，列表显示“模型已改，要重新发布”。
   4. 重新发布，又能对话了。
   5. 把温度改回去，同样要确认，再重新发布一次。
6. **编辑冲突**：
   1. 在两个浏览器窗口打开同一个 Agent 的编辑页。
   2. 第一个窗口保存，第二个窗口再保存，提示“已经被别人改过”。
7. **比较和恢复**：
   1. 拿旧版本和草稿比较。
   2. 恢复旧版本：看预览清单，然后确认。线上版本不变。
   3. 再发布，版本号继续往上。
8. **执行详情**：
   1. 打开一条新的执行，显示“实际配置”。
   2. 升级前的执行显示“没有记录”。

## 回退

和[升级到 2.3.1](upgrade-2.3.1.md)的“回退”一样：

1. 停止所有写入。
2. 先保存一份当前数据库。
3. 用 `$B/db.dump` 恢复数据库（恢复在一个事务里完成）。
4. 代码切回 `$B/git-sha.txt` 里的提交，重新打包并启动。
5. 检查数据库版本是 `0007`。

- **不能用 `alembic downgrade` 回退。**
  - 升级后发布过、运行过任务、改过模型配置或路由，或者有 Agent 的线上版本用着停用的路由，都会拒绝。回退会改变运行方式，或者丢记录。
  - 所以一律用备份恢复。
- 回退后路由的含义也回到原来：升级后停用的路由，会让用它的已发布 Agent 再次停下。

## 这些命令在哪里验证过

- **备份和恢复命令**：和 2.3.1 一样，在临时数据库里用合成数据演练过。
- **迁移 0008 的拒绝升级、拒绝回退检查**：自动化测试覆盖，用的是合成数据。
- **这份文档里的步骤**：没有在你的 WSL2 环境上执行过。
