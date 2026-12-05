import { ElMessageBox } from 'element-plus'
import { ApiError, showError } from '@/api/http'
import type { Impact, ImpactAgent } from '@/types'

const names = (xs: ImpactAgent[]) => xs.map((x) => `${x.name}（${x.kind === 'test' ? '调试中' : `v${x.version_no}`}）`).join('、')

/** 影响清单写成一段话给管理员看。 */
export function describeImpact(d: Impact): string {
  const parts = []
  if (d.immediate.length) parts.push(`马上受影响（正在使用）：${names(d.immediate)}。`)
  if (d.potential.length) parts.push(`以后可能受影响（已停用或归档，现在不运行）：${names(d.potential)}。`)
  if (d.others) parts.push('还有你看不到的 Agent 受影响。')
  parts.push('确认修改后，受影响的已发布版本会拒绝新的执行（已经排队、还没开跑的任务也会被拒绝），直到重新发布与新配置一致的版本；已经在运行的不受影响。')
  if (d.potential.length) parts.push('停用或归档的 Agent 以后要再用，也要先重新发布。')
  parts.push('不会自动重新发布，也不会自动回滚。')
  return parts.join('')
}

/**
 * 改模型或供应商：先正常提交；服务器说会影响已发布的版本时，列出影响范围让管理员确认，确认后带上凭证再提交一次。
 * run(token, silent)：token 是确认凭证，silent 表示第一次提交出错时先不弹提示，由这里决定怎么提示。
 */
export async function withImpactConfirm<T>(run: (token?: string, silent?: boolean) => Promise<T>): Promise<T> {
  try {
    return await run(undefined, true)
  } catch (e) {
    if (!(e instanceof ApiError) || e.code !== 'MODEL_CHANGE_NEEDS_CONFIRM') {
      if (e instanceof ApiError) showError(e)
      throw e
    }
    const d = e.details as Impact
    await ElMessageBox.confirm(describeImpact(d), '这次修改会影响已发布的 Agent', {
      type: 'warning', confirmButtonText: '确认修改', cancelButtonText: '先不改',
    })
    return run(d.token)
  }
}
