# 数据库

PostgreSQL，31 张业务表，全部由 Alembic 建立。

| 模块 | 表 |
|---|---|
| 用户和权限 | sys_user, sys_organization, sys_team, sys_team_member, sys_role, sys_permission, sys_user_role, sys_role_permission |
| 模型 | model_provider, model_credential, model_deployment, model_route |
| Agent | agent_definition, agent_version, agent_model_binding, agent_tool_binding, agent_skill_binding, agent_grant |
| 工具 | mcp_server, tool_definition, tool_permission |
| Skills | skill_definition, skill_version, skill_grant |
| 对话和执行 | conversation, message, execution, execution_event, tool_call, model_call |
| 审计 | audit_log |

比原需求多两张：`agent_grant` 和 `skill_grant`，记录哪些团队可以用。

## 迁移

| 编号 | 内容 |
|---|---|
| 0001 | 建表 |
| 0002 | 触发器：已发布版本、审计日志、Skill 版本不能改 |
| 0003 | 两个互相引用的外键 |
| 0004 | 账号不分大小写唯一；一套部署只能有一个企业 |
| 0005 | 临时密码由谁设置、是否进过团队（已有账号自动补上） |

## 靠数据库保证的规则

- 账号不分大小写，不能重复。
- 只能有一个企业。
- 一个会话同一时间只有一个任务在跑。
- 只有一条默认模型路由。
- 执行状态只能是规定的 7 种。
- Agent 的正式版本号不重复。

## 团队归属

- 直接属于团队：Agent、会话、执行（有 `team_id`）。
- 靠授权使用：工具、Skills、被分享的 Agent。
- 全平台共用：模型、MCP 服务，由管理员管理。
