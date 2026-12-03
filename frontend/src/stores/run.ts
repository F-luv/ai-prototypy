import { reactive } from 'vue'
import type { ExecEvent, Execution } from '@/types'

export interface StepTool { kind: 'tool'; id: string; name: string; server: string; status: string; duration: number | null; summary: string | null }
export interface StepText { kind: 'step' | 'note'; text: string }
export type Step = StepTool | StepText

/** 一次执行在界面上的状态。实时事件和历史事件都用同一个函数处理。 */
export interface RunView {
  executionId: string
  status: string
  text: string
  steps: Step[]
  inputTokens: number
  outputTokens: number
  modelCalls: number
  error: string | null
  cancelRequested: boolean
  pendingApproval: { toolCallId: string; toolName: string } | null
}

export function newRun(e: Pick<Execution, 'id' | 'status' | 'error_message' | 'cancel_requested_at'>): RunView {
  return reactive({
    executionId: e.id, status: e.status, text: '', steps: [], inputTokens: 0, outputTokens: 0, modelCalls: 0,
    error: e.error_message, cancelRequested: !!e.cancel_requested_at, pendingApproval: null,
  })
}

export function applyEvent(run: RunView, event: string, d: Record<string, unknown>): void {
  switch (event) {
    case 'status':
      run.status = String(d.status)
      run.pendingApproval = d.status === 'WAITING_APPROVAL' ? { toolCallId: String(d.tool_call_id), toolName: String(d.tool_name) } : null
      if (d.error_message) run.error = String(d.error_message)
      if (d.text) run.text = String(d.text)
      break
    case 'text_delta':
      run.text += String(d.text)
      break
    case 'note': // 调用工具之前说的话，挪到执行步骤里
      run.text = ''
      run.steps.push({ kind: 'note', text: String(d.text) })
      break
    case 'step':
      run.steps.push({ kind: 'step', text: String(d.label) })
      break
    case 'tool_call': {
      const tool: StepTool = {
        kind: 'tool', id: String(d.id), name: String(d.tool_name), server: String(d.server ?? ''), status: String(d.status),
        duration: (d.duration_ms as number | null) ?? null, summary: (d.summary as string | null) ?? null,
      }
      const i = run.steps.findIndex((s) => s.kind === 'tool' && s.id === tool.id)
      if (i >= 0) run.steps[i] = tool
      else run.steps.push(tool)
      break
    }
    case 'model_call':
      run.modelCalls += 1
      run.inputTokens += Number(d.input_tokens ?? 0)
      run.outputTokens += Number(d.output_tokens ?? 0)
      break
    case 'done':
      run.status = String(d.status)
      run.pendingApproval = null
      break
  }
}

export function replay(e: Execution, events: ExecEvent[]): RunView {
  const run = newRun(e)
  for (const x of events) applyEvent(run, x.event_type, x.payload)
  run.status = e.status
  return run
}
