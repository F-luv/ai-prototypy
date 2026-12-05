export interface Envelope<T> { code: string; message: string; data: T; trace_id: string; details?: unknown }
export interface Page<T> { items: T[]; total: number; page: number; size: number }
export interface TeamBrief { id: string; name: string; member_role?: string }
export interface Me {
  id: string; username: string; display_name: string; email: string | null
  must_change_password: boolean; permissions: string[]; teams: TeamBrief[]
}
export interface User {
  id: string; username: string; display_name: string; email: string | null; status: string
  must_change_password: boolean; last_login_at: string | null; created_at: string; role_ids: string[]
}
export interface UserBrief { id: string; username: string; display_name: string }
export interface UserDetail extends User { teams: TeamBrief[]; permissions: string[] }
export interface Role { id: string; code: string; name: string; description: string; is_system: boolean; permissions: string[] }
export interface Permission { code: string; name: string; module: string }
export interface Team { id: string; name: string; code: string; description: string; status: string; created_at: string; member_count: number }
export interface Member { user_id: string; username: string; display_name: string; member_role: string }
export interface AuditLog {
  id: string; created_at: string; username: string | null; action: string; resource_type: string
  resource_id: string | null; outcome: string; detail: Record<string, unknown>; ip: string | null; trace_id: string | null
}
export interface Provider {
  id: string; name: string; provider_type: string; api_protocol: string; base_url: string; status: string
  has_credential: boolean; api_key_masked: string | null
}
export interface Deployment {
  id: string; provider_id: string; provider_name: string; provider_type: string; name: string; model_name: string
  model_type: string; capabilities: string[]; status: string; api_protocol: string; runtime_type: string
  max_output_tokens: number | null; temperature: number | null; timeout_seconds: number | null
  scope: string; team_ids: string[]; test_state: 'untested' | 'passed' | 'failed' | 'stale'
  verified_capabilities: Record<string, boolean>; last_test_at: string | null; last_test_ok: boolean | null
  last_test_message: string | null; last_test_code: string | null; last_test_latency_ms: number | null
}
export interface ModelRoute {
  id: string; code: string; name: string; deployment_id: string; deployment_name: string
  provider_type: string; runtime_type: string; is_default: boolean; status: string
}
export interface McpServer {
  id: string; code: string; name: string; description: string; transport: string; url: string | null
  launcher_key: string | null; auth_type: string; auth_header: string | null; auth_masked: string | null
  status: string; health: string; health_message: string | null; last_checked_at: string | null; tool_count: number
}
export interface Tool {
  id: string; server_id: string; server_code: string; server_name: string; tool_name: string; description: string
  input_schema: Record<string, unknown>; output_schema: Record<string, unknown> | null
  enabled: boolean; available: boolean; permission_policy: string; scope: string; team_ids: string[]
}
export interface ToolOption { id: string; server_name: string; tool_name: string; description: string; permission_policy: string }
export interface Skill {
  id: string; code: string; name: string; description: string; scope: string; status: string
  team_ids: string[]; version_no: number; instructions: string; updated_at: string
}
/** Agent 级模型参数：只含设置了的，空表示沿用模型中心的配置 */
export interface ModelParams { temperature?: number | null; max_output_tokens?: number | null }
/** 输入变量：只用在系统提示词里的非敏感业务数据，写法 {{name}} */
export interface VariableDef {
  name: string; label: string; type: 'text' | 'enum'; required: boolean; default: string | null
  options: string[]; max_length: number | null; description: string
}
export interface AgentConfig {
  name: string; description: string; runtime_type: string; model_route_id: string; system_prompt: string
  max_turns: number; permission_policy: string; tool_ids: string[]; skill_ids: string[]; grant_team_ids: string[]
  model_params: ModelParams; variables: VariableDef[]; opening: string
}
export interface Agent extends Omit<AgentConfig, 'model_route_id'> {
  id: string; team_id: string; team_name: string; code: string; status: string
  current_version_no: number | null; updated_at: string; model_route_id: string | null; archived_at: string | null
  /** 草稿每改一次、每发布一次加 1。保存和发布要带上，对不上说明别人改过 */
  revision: number
  /** 草稿和线上版本的有效配置不一样（包括路由换了模型） */
  has_unpublished_changes: boolean
  /** 线上版本锁定的模型配置改过或查不到，要重新发布 */
  model_changed: boolean
}
export interface CheckItem { code: string; message: string }
export interface CheckReport { ok: boolean; errors: CheckItem[]; warnings: CheckItem[] }
/** draft：草稿能不能发布；current：线上版本能不能启用，没发布过时为空 */
export interface AgentCheck { draft: CheckReport; current: CheckReport | null }
export interface AgentVersion {
  id: string; version_no: number; runtime_type: string; system_prompt: string; max_turns: number
  permission_policy: string; tools: { tool_name: string; server_code: string }[]
  skills: { name: string; version_no: number }[]; release_note: string; created_at: string
  model: PinnedModel | null; model_params?: ModelParams; variables?: VariableDef[]; opening?: string
}
/** 版本锁定的模型。base_url 只给能管理模型的人 */
export interface PinnedModel {
  source: 'publish' | 'test' | 'migration'; state: 'pinned' | 'unresolvable'; changed: boolean
  deployment_name?: string; model_name?: string; provider_type?: string; api_protocol?: string; model_type?: string
  max_output_tokens?: number | null; temperature?: number | null; base_url?: string
  fingerprint: string | null; created_at: string
}
export interface DiffChange { field: string; label: string; before: unknown; after: unknown; note?: string }
export interface AgentDiff { base: string; target: string; changes: DiffChange[] }
export interface RestoreItem { kind: string; status: 'ok' | 'changed' | 'unusable' | 'warn' | 'missing' | 'kept'; name: string; detail: string }
/** blocked 不为空时不能恢复，写着原因（比如原来的模型路由查不到） */
export interface RestorePlan { version_no: number; revision: number; items: RestoreItem[]; digest: string; blocked: string | null }
export interface ImpactAgent { agent_id: string; code: string; name: string; version_no: number; kind: string }
/** 改模型配置的影响：immediate 马上受影响，potential 停用或归档、以后可能受影响，others 还有看不到的 */
export interface Impact { token?: string; immediate: ImpactAgent[]; potential: ImpactAgent[]; others: boolean }
export interface UsableAgent {
  id: string; name: string; description: string; runtime_type: string; version_no: number
  model_name: string; tool_names: string[]; team_ids: string[]
  /** 线上版本的输入变量和开场白（开场白只在界面显示，不发给模型） */
  variables?: VariableDef[]; opening?: string
}
export interface Conversation {
  id: string; title: string; agent_id: string; agent_name: string; team_id: string; is_test: boolean; updated_at: string
  /** 会话开始时填的变量值，整个会话固定 */
  variables?: Record<string, string>
}
export interface Message { id: string; seq: number; role: 'user' | 'assistant'; content: string; execution_id: string | null; created_at: string }
export interface Execution {
  id: string; conversation_id: string; user_message_id: string; agent_id: string; agent_name: string
  agent_version_no: number; runtime_type: string; model_name: string; username: string; team_name: string
  /** 调试执行实际用的草稿 revision */
  draft_revision?: number | null
  status: string; start_time: string | null; end_time: string | null; duration_ms: number | null
  error_code: string | null; error_message: string | null; input_tokens: number; output_tokens: number
  cancel_requested_at: string | null; terminated_at: string | null; created_at: string
  result?: string | null; trace_id?: string | null; is_owner?: boolean; content_visible?: boolean
  /** 这次实际用的模型配置。升级前的旧记录为空；base_url 只给能管理模型的人 */
  model_trace?: Record<string, unknown> | null
}
export interface ExecEvent { seq: number; event_type: string; payload: Record<string, unknown>; created_at: string }
export interface ToolCallBrief {
  id: string; tool_name: string; server_code: string; status: string
  error_message: string | null; duration_ms: number | null; created_at: string; execution_id: string
}
export interface ToolCall extends ToolCallBrief { arguments: Record<string, unknown> | null; result: string | null }
export interface ModelCall {
  id: string; model_name: string; status: string; input_tokens: number; output_tokens: number
  cache_read_tokens: number; cache_write_tokens: number; stop_reason: string | null
  duration_ms: number | null; error_message: string | null; created_at: string
}
export interface Usage {
  daily: { day: string; calls: number; input_tokens: number; output_tokens: number }[]
  by_model: { name: string; calls: number; input_tokens: number; output_tokens: number; errors: number; avg_duration_ms: number | null }[]
  by_agent: { name: string; calls: number; input_tokens: number; output_tokens: number }[]
  executions: { status: string; count: number }[]
  tools: { name: string; calls: number; failures: number }[]
}
export interface Problem { code: string; message: string; hint: string }
export interface ParamSupport {
  temperature: { status: 'unsupported' | 'unverified'; note: string }
  max_output_tokens: { status: 'unverified'; cap: number | null; note: string }
}
/** 资源选择器里的一个模型：路由是次要信息，usable 表示能给这个 Agent 用 */
export interface RouteChoice {
  id: string; code: string; name: string; is_default: boolean; deployment_id: string; deployment_name: string
  model_name: string; provider_name: string; runtime_type: string; usable: boolean; errors: Problem[]
  warnings: Problem[]; key: string; test_state: string; tool_calls: 'verified' | 'declared' | 'failed' | 'missing'
  params: ParamSupport; bound: boolean; base_url?: string
}
export interface ToolChoice {
  id: string; server_name: string; tool_name: string; description: string; permission_policy: string
  usable: boolean; reason: string | null; bound: boolean
}
export interface SkillChoice { id: string; name: string; description: string; usable: boolean; reason: string | null; bound: boolean }
export interface ResourceOptions {
  team: { id: string; name: string }; runtime_type: string | null; share_team_ids: string[]
  routes: RouteChoice[]; tools: ToolChoice[]; skills: SkillChoice[]; can_create_route: boolean
}
export interface CopyPlan {
  source: string; route_problem: string | null; unusable: { tools: string[]; skills: string[] }
  notes: string[]; code_taken: boolean; suggested_code: string; agent?: Agent
}
