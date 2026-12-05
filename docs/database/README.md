# 数据库

PostgreSQL，32 张业务表，全部由 Alembic 建立。

| 模块 | 表 |
|---|---|
| 用户和权限 | sys_user, sys_organization, sys_team, sys_team_member, sys_role, sys_permission, sys_user_role, sys_role_permission |
| 模型 | model_provider, model_credential, model_deployment, model_route, model_grant |
| Agent | agent_definition, agent_version, agent_model_binding, agent_tool_binding, agent_skill_binding, agent_grant |
| 工具 | mcp_server, tool_definition, tool_permission |
| Skills | skill_definition, skill_version, skill_grant |
| 对话和执行 | conversation, message, execution, execution_event, tool_call, model_call |
| 审计 | audit_log |

比原需求多三张：`agent_grant`、`skill_grant` 和 `model_grant`，记录哪些团队可以用。

## 迁移

| 编号 | 内容 |
|---|---|
| 0001 | 建表 |
| 0002 | 触发器：已发布版本、审计日志、Skill 版本不能改 |
| 0003 | 两个互相引用的外键 |
| 0004 | 账号不分大小写唯一；一套部署只能有一个企业 |
| 0005 | 临时密码由谁设置、是否进过团队（已有账号自动补上） |
| 0006 | 模型协议、参数、团队授权、测试结果。已有模型保持全部团队可用，新模型默认没有授权 |
| 0007 | Agent 状态分开：`published` 改名为 `enabled`，新增 `archived`（已归档）和归档时间、归档人。升级前能用的 Agent 升级后仍能用 |
| 0008 | 已发布版本锁定模型（新表 `agent_version_model`）；草稿和模型、供应商的 `revision`；执行记录记下实际用的配置指纹和超时 |
| 0009 | 2.3.3 Agent 工作台：草稿和版本加 Agent 级模型参数、输入变量定义、开场白；调试版本加有效配置摘要（同一份配置只有一个调试版本，部分唯一索引）和来源 revision；会话加输入变量值；执行记录加调试实际用的草稿 revision。只加列和索引 |

0006 可以回退。但如果有模型没授权给全部团队（停用的也算），回退会被拒绝，因为旧版本没有这种限制。

0007 升级前会先检查已有数据，有不认识的值或互相矛盾的记录就停下，不会猜着改。
0007 可以回退。但如果有已归档的 Agent，回退会被拒绝，因为旧版本表达不了“已归档”。
0008 升级前会检查：还有没结束的任务，或者有启用的 Agent 用着停用的路由（升级后它会恢复可用），都会停下。
已有版本按“迁移那一刻路由指向的模型”补记锁定，标为“升级时记录”，不当作当初发布时的配置。
0008 只在回退不改变任何运行行为、不丢记录时才允许回退：升级后发布过、运行过，模型配置或路由指向改过，或者有 Agent 的线上版本用着停用的路由，都会拒绝。

0009 升级前会检查还有没结束的任务。只要用过任何新功能（模型参数、变量、开场白、调试复用、升级后生成的版本、会话变量、调试 revision），就拒绝回退，请用升级前的备份恢复。
回退代码时，要同时恢复升级前的数据库备份，不能只换代码。

## 靠数据库保证的规则

- 账号不分大小写，不能重复。
- 只能有一个企业。
- 一个会话同一时间只有一个任务在跑。
- 只有一条默认模型路由。
- 版本锁定的模型记录只能新增，不能改、不能删。
- 每个新版本在提交时必须已经有锁定记录。
- 执行状态只能是规定的 7 种。
- Agent 的正式版本号不重复。
- Agent 的状态只能是 5 种：草稿、启用、停用、已归档、已删除。运行时和权限策略也只能取规定的值。
- 草稿和已删除的 Agent 没有线上版本；启用、停用、已归档的一定有。只有已归档的有归档时间。

## 团队归属

- 直接属于团队：Agent、会话、执行（有 `team_id`）。
- 靠授权使用：工具、Skills、模型、被分享的 Agent。
- 全平台共用：模型供应商、MCP 服务，由管理员管理。
