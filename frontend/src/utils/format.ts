export function formatTime(v: string | null | undefined): string {
  if (!v) return '—'
  const d = new Date(v)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
export function formatDuration(ms: number | null | undefined): string {
  if (ms == null) return '—'
  return ms < 1000 ? `${ms} 毫秒` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} 秒` : `${Math.floor(ms / 60_000)} 分 ${Math.round((ms % 60_000) / 1000)} 秒`
}
type TagType = 'success' | 'warning' | 'danger' | 'info' | 'primary'
export const STATUS: Record<string, [string, TagType]> = {
  PENDING: ['待提交', 'info'], QUEUED: ['排队中', 'info'], RUNNING: ['执行中', 'primary'],
  WAITING_APPROVAL: ['等待确认', 'warning'], COMPLETED: ['已完成', 'success'], FAILED: ['失败', 'danger'], CANCELLED: ['已取消', 'info'],
  CHECKING: ['检查中', 'info'], SUCCESS: ['成功', 'success'], DENIED: ['已拒绝', 'danger'], REJECTED: ['用户拒绝', 'warning'],
  PENDING_APPROVAL: ['等待确认', 'warning'], APPROVED: ['已同意', 'primary'],
  success: ['成功', 'success'], error: ['失败', 'danger'], cancelled: ['已取消', 'info'], failure: ['失败', 'danger'],
  enabled: ['启用', 'success'], disabled: ['停用', 'info'], active: ['正常', 'success'], draft: ['草稿', 'info'], published: ['已发布', 'success'], archived: ['已归档', 'warning'],
  healthy: ['正常', 'success'], unhealthy: ['异常', 'danger'], unknown: ['未检测', 'info'],
}
export const PROVIDERS: Record<string, string> = {
  anthropic: 'Anthropic Claude', openai: 'OpenAI', deepseek: 'DeepSeek', openai_compatible: 'OpenAI 兼容', local: '本地模型',
}
export const PROTOCOLS: Record<string, string> = { anthropic_messages: 'Anthropic Messages', openai_chat: 'OpenAI Chat Completions' }
export const RUNTIMES: Record<string, string> = { claude: 'Claude Runtime', generic: 'Generic Runtime' }
export const isActive = (s: string) => ['PENDING', 'QUEUED', 'RUNNING', 'WAITING_APPROVAL'].includes(s)
