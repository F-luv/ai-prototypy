import type * as T from '@/types'
import { del, get, patch, post, put, type Options } from './http'

type P = Record<string, unknown>
export const authApi = {
  login: (username: string, password: string) => post('/auth/login', { username, password }, { silent: true }),
  logout: () => post('/auth/logout'),
  me: () => get<T.Me>('/auth/me', {}, { silent: true }),
  changePassword: (old_password: string, new_password: string) => post('/auth/change-password', { old_password, new_password }),
}
export const systemApi = {
  users: (p: P) => get<T.Page<T.User>>('/users', p),
  userDetail: (id: string) => get<T.UserDetail>(`/users/${id}`),
  lookupUser: (username: string) => get<T.UserBrief[]>('/users/lookup', { username }),
  createUser: (d: P) => post<T.User>('/users', d),
  updateUser: (id: string, d: P) => patch<T.User>(`/users/${id}`, d),
  resetPassword: (id: string, new_password: string) => post(`/users/${id}/reset-password`, { new_password }),
  teams: (p: P) => get<T.Page<T.Team>>('/teams', p),
  teamOptions: () => get<T.TeamBrief[]>('/teams/options'),
  createTeam: (d: P) => post<T.Team>('/teams', d),
  updateTeam: (id: string, d: P) => patch<T.Team>(`/teams/${id}`, d),
  members: (id: string) => get<T.Member[]>(`/teams/${id}/members`),
  putMember: (id: string, user_id: string, member_role: string) => put(`/teams/${id}/members`, { user_id, member_role }),
  removeMember: (id: string, userId: string) => del(`/teams/${id}/members/${userId}`),
  roles: () => get<T.Role[]>('/roles'),
  permissions: () => get<T.Permission[]>('/roles/permissions'),
  createRole: (d: P) => post<T.Role>('/roles', d),
  updateRole: (id: string, d: P) => put<T.Role>(`/roles/${id}`, d),
  deleteRole: (id: string) => del(`/roles/${id}`),
  org: () => get<{ name: string; description: string }>('/organization'),
  updateOrg: (d: P) => put('/organization', d),
  audit: (p: P) => get<T.Page<T.AuditLog>>('/audit-logs', p),
}
export const modelApi = {
  providers: (p: P) => get<T.Page<T.Provider>>('/models/providers', p),
  createProvider: (d: P) => post('/models/providers', d),
  updateProvider: (id: string, d: P, o?: Options) => patch(`/models/providers/${id}`, d, o),
  deleteProvider: (id: string) => del(`/models/providers/${id}`),
  clearCredential: (id: string) => del(`/models/providers/${id}/credential`),
  deployments: (p: P) => get<T.Page<T.Deployment>>('/models/deployments', p),
  createDeployment: (d: P) => post('/models/deployments', d),
  updateDeployment: (id: string, d: P, o?: Options) => patch(`/models/deployments/${id}`, d, o),
  deleteDeployment: (id: string) => del(`/models/deployments/${id}`),
  /** 只给 keep_team_ids 留授权后，哪些 Agent 会用不了这个模型。只是提示 */
  deploymentUsers: (id: string, keep_team_ids: string[]) =>
    get<{ agents: { id: string; code: string; name: string }[]; others: boolean }>(`/models/deployments/${id}/users`, { keep_team_ids }),
  testDeployment: (id: string) => post<{ ok: boolean; code: string; message: string; latency_ms: number; verified: Record<string, boolean> }>(`/models/deployments/${id}/test`),
  routes: () => get<T.ModelRoute[]>('/models/routes'),
  createRoute: (d: P) => post('/models/routes', d),
  updateRoute: (id: string, d: P) => patch(`/models/routes/${id}`, d),
  deleteRoute: (id: string) => del(`/models/routes/${id}`),
}
export const toolApi = {
  servers: (p: P) => get<T.Page<T.McpServer>>('/mcp-servers', p),
  launchers: () => get<{ key: string; description: string }[]>('/mcp-servers/launchers'),
  createServer: (d: P) => post('/mcp-servers', d),
  updateServer: (id: string, d: P) => patch(`/mcp-servers/${id}`, d),
  deleteServer: (id: string) => del(`/mcp-servers/${id}`),
  testServer: (id: string) => post<{ ok: boolean; message: string; tool_count: number }>(`/mcp-servers/${id}/test`),
  syncServer: (id: string) => post<{ added: number; updated: number; missing: number }>(`/mcp-servers/${id}/sync`),
  tools: (p: P) => get<T.Page<T.Tool>>('/tools', p),
  updateTool: (id: string, d: P) => patch<T.Tool>(`/tools/${id}`, d),
  toolCalls: (id: string, p: P) => get<T.Page<T.ToolCallBrief>>(`/tools/${id}/calls`, p),
  options: (team_id: string) => get<T.ToolOption[]>('/tools/options', { team_id }),
}
export const skillApi = {
  list: (p: P) => get<T.Page<T.Skill>>('/skills', p),
  create: (d: P) => post('/skills', d),
  update: (id: string, d: P) => patch(`/skills/${id}`, d),
  remove: (id: string) => del(`/skills/${id}`),
  options: (team_id: string) => get<{ id: string; name: string; description: string }[]>('/skills/options', { team_id }),
}
export const agentApi = {
  usable: () => get<T.UsableAgent[]>('/agents/usable'),
  list: (p: P) => get<T.Page<T.Agent>>('/agents', p),
  create: (d: P) => post<T.Agent>('/agents', d),
  update: (id: string, d: P, o?: Options) => put<T.Agent>(`/agents/${id}`, d, o),
  remove: (id: string) => del(`/agents/${id}`),
  detail: (id: string, o?: Options) => get<T.Agent>(`/agents/${id}`, {}, o),
  /** 资源选择器。已有 Agent 由服务端按它真实的归属团队判断 */
  resourceOptions: (p: { agent_id?: string; team_id?: string; runtime_type?: string; share_team_ids?: string[] }) =>
    get<T.ResourceOptions>('/agents/resource-options', p),
  copy: (id: string, d: P, o?: Options) => post<T.CopyPlan>(`/agents/${id}/copy`, d, o),
  publish: (id: string, release_note: string, expected_revision: number, o?: Options) =>
    post<T.AgentVersion>(`/agents/${id}/publish`, { release_note, expected_revision }, o),
  check: (id: string) => get<T.AgentCheck>(`/agents/${id}/check`),
  enable: (id: string, o?: Options) => post(`/agents/${id}/enable`, undefined, o),
  disable: (id: string) => post(`/agents/${id}/disable`),
  archive: (id: string) => post(`/agents/${id}/archive`),
  unarchive: (id: string) => post(`/agents/${id}/unarchive`),
  versions: (id: string) => get<T.AgentVersion[]>(`/agents/${id}/versions`),
  /** base、target 取 draft、current 或版本编号 */
  diff: (id: string, base: string, target: string) => get<T.AgentDiff>(`/agents/${id}/diff`, { base, target }),
  restorePreview: (id: string, vid: string) => post<T.RestorePlan>(`/agents/${id}/versions/${vid}/restore-preview`),
  restore: (id: string, vid: string, expected_revision: number, digest: string) =>
    post<T.Agent>(`/agents/${id}/versions/${vid}/restore`, { expected_revision, digest }),
}
export const chatApi = {
  list: (p: P) => get<T.Page<T.Conversation>>('/conversations', p),
  create: (agent_id: string, team_id: string, variables: Record<string, string> = {}) =>
    post<T.Conversation>('/conversations', { agent_id, team_id, variables }),
  createTest: (agent_id: string, variables: Record<string, string> = {}) =>
    post<T.Conversation>('/conversations/test', { agent_id, variables }),
  /** 自己在这个 Agent 上最近的调试会话，没有就是 null */
  latestTest: (agent_id: string) => get<T.Conversation | null>('/conversations/test/latest', { agent_id }),
  rename: (id: string, title: string) => patch<T.Conversation>(`/conversations/${id}`, { title }),
  remove: (id: string) => del(`/conversations/${id}`),
  messages: (id: string) => get<T.Message[]>(`/conversations/${id}/messages`),
  executions: (id: string) => get<T.Execution[]>(`/conversations/${id}/executions`),
  /** 调试会话要带上看到的草稿 revision */
  send: (id: string, content: string, expected_revision?: number) =>
    post<{ message: T.Message; execution: T.Execution }>(`/conversations/${id}/messages`, { content, expected_revision }),
  rerun: (id: string, expected_revision?: number) => post<T.Execution>(`/conversations/${id}/rerun`, { expected_revision }),
}
export const executionApi = {
  list: (p: P) => get<T.Page<T.Execution>>('/executions', p),
  detail: (id: string) => get<T.Execution>(`/executions/${id}`),
  events: (id: string) => get<T.ExecEvent[]>(`/executions/${id}/events`),
  toolCalls: (id: string) => get<T.ToolCall[]>(`/executions/${id}/tool-calls`),
  modelCalls: (id: string) => get<T.ModelCall[]>(`/executions/${id}/model-calls`),
  cancel: (id: string) => post<{ status: string; message: string }>(`/executions/${id}/cancel`),
  decide: (id: string, callId: string, decision: 'approve' | 'reject') => post(`/executions/${id}/tool-calls/${callId}/decision`, { decision }),
  usage: (days: number) => get<T.Usage>('/monitoring/usage', { days }),
}
