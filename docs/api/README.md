# 接口清单

由 `scripts/gen-api-docs.sh` 从代码生成，不要手改。

- 返回格式：`{code, message, data, trace_id}`，成功时 `code` 是 `OK`。
- 除登录外都要先登录。写操作要带请求头 `X-Requested-With: aap`。
- 开发环境可以在 `/api/docs` 查看参数，正式环境关闭。
- `/executions/{id}/stream` 是 SSE，事件有 `status`、`text_delta`、`note`、`step`、`tool_call`、`model_call`、`done`。

## 认证

| 方法 | 路径 |
|---|---|
| POST | `/api/v1/auth/login` |
| POST | `/api/v1/auth/logout` |
| GET | `/api/v1/auth/me` |
| POST | `/api/v1/auth/change-password` |

## 用户

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/users` |
| POST | `/api/v1/users` |
| GET | `/api/v1/users/lookup` |
| GET | `/api/v1/users/{user_id}` |
| PATCH | `/api/v1/users/{user_id}` |
| POST | `/api/v1/users/{user_id}/reset-password` |

## 组织

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/organization` |
| PUT | `/api/v1/organization` |

## 团队

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/teams/options` |
| GET | `/api/v1/teams` |
| POST | `/api/v1/teams` |
| PATCH | `/api/v1/teams/{team_id}` |
| GET | `/api/v1/teams/{team_id}/members` |
| PUT | `/api/v1/teams/{team_id}/members` |
| DELETE | `/api/v1/teams/{team_id}/members/{user_id}` |

## 角色与权限

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/roles/permissions` |
| GET | `/api/v1/roles` |
| POST | `/api/v1/roles` |
| PUT | `/api/v1/roles/{role_id}` |
| DELETE | `/api/v1/roles/{role_id}` |

## 模型中心

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/models/providers` |
| POST | `/api/v1/models/providers` |
| PATCH | `/api/v1/models/providers/{provider_id}` |
| DELETE | `/api/v1/models/providers/{provider_id}` |
| GET | `/api/v1/models/providers/{provider_id}/impact` |
| DELETE | `/api/v1/models/providers/{provider_id}/credential` |
| GET | `/api/v1/models/deployments` |
| POST | `/api/v1/models/deployments` |
| PATCH | `/api/v1/models/deployments/{deployment_id}` |
| DELETE | `/api/v1/models/deployments/{deployment_id}` |
| GET | `/api/v1/models/deployments/{deployment_id}/users` |
| GET | `/api/v1/models/deployments/{deployment_id}/impact` |
| POST | `/api/v1/models/deployments/{deployment_id}/test` |
| GET | `/api/v1/models/routes` |
| POST | `/api/v1/models/routes` |
| PATCH | `/api/v1/models/routes/{route_id}` |
| DELETE | `/api/v1/models/routes/{route_id}` |

## Agent

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/agents/usable` |
| GET | `/api/v1/agents/resource-options` |
| GET | `/api/v1/agents` |
| POST | `/api/v1/agents` |
| GET | `/api/v1/agents/{agent_id}` |
| PUT | `/api/v1/agents/{agent_id}` |
| DELETE | `/api/v1/agents/{agent_id}` |
| POST | `/api/v1/agents/{agent_id}/publish` |
| POST | `/api/v1/agents/{agent_id}/copy` |
| POST | `/api/v1/agents/{agent_id}/disable` |
| POST | `/api/v1/agents/{agent_id}/enable` |
| GET | `/api/v1/agents/{agent_id}/check` |
| POST | `/api/v1/agents/{agent_id}/archive` |
| POST | `/api/v1/agents/{agent_id}/unarchive` |
| GET | `/api/v1/agents/{agent_id}/versions` |
| GET | `/api/v1/agents/{agent_id}/versions/{version_id}` |
| GET | `/api/v1/agents/{agent_id}/diff` |
| POST | `/api/v1/agents/{agent_id}/versions/{version_id}/restore-preview` |
| POST | `/api/v1/agents/{agent_id}/versions/{version_id}/restore` |

## 会话

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/conversations` |
| POST | `/api/v1/conversations` |
| POST | `/api/v1/conversations/test` |
| GET | `/api/v1/conversations/test/latest` |
| PATCH | `/api/v1/conversations/{conversation_id}` |
| DELETE | `/api/v1/conversations/{conversation_id}` |
| GET | `/api/v1/conversations/{conversation_id}/messages` |
| POST | `/api/v1/conversations/{conversation_id}/messages` |
| POST | `/api/v1/conversations/{conversation_id}/rerun` |
| GET | `/api/v1/conversations/{conversation_id}/executions` |

## 执行

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/executions` |
| GET | `/api/v1/executions/{execution_id}` |
| GET | `/api/v1/executions/{execution_id}/events` |
| GET | `/api/v1/executions/{execution_id}/tool-calls` |
| GET | `/api/v1/executions/{execution_id}/model-calls` |
| POST | `/api/v1/executions/{execution_id}/cancel` |
| POST | `/api/v1/executions/{execution_id}/tool-calls/{tool_call_id}/decision` |
| GET | `/api/v1/executions/{execution_id}/stream` |

## MCP 服务

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/mcp-servers/launchers` |
| GET | `/api/v1/mcp-servers` |
| POST | `/api/v1/mcp-servers` |
| PATCH | `/api/v1/mcp-servers/{server_id}` |
| DELETE | `/api/v1/mcp-servers/{server_id}` |
| POST | `/api/v1/mcp-servers/{server_id}/test` |
| POST | `/api/v1/mcp-servers/{server_id}/sync` |

## 工具

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/tools` |
| GET | `/api/v1/tools/options` |
| PATCH | `/api/v1/tools/{tool_id}` |
| GET | `/api/v1/tools/{tool_id}/calls` |

## Skills

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/skills` |
| POST | `/api/v1/skills` |
| GET | `/api/v1/skills/options` |
| PATCH | `/api/v1/skills/{skill_id}` |
| DELETE | `/api/v1/skills/{skill_id}` |

## 监控

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/monitoring/usage` |

## 审计

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/audit-logs` |
