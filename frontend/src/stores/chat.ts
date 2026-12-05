import { defineStore } from 'pinia'
import { computed, ref, shallowRef } from 'vue'
import { agentApi, chatApi, executionApi } from '@/api'
import { streamExecution } from '@/api/sse'
import type { Conversation, Execution, Message, UsableAgent } from '@/types'
import { isActive } from '@/utils/format'
import { applyEvent, newRun, replay, type RunView } from './run'

export const useChat = defineStore('chat', () => {
  const agents = ref<UsableAgent[]>([])
  const agentId = ref('')
  const teamId = ref('')
  const conversations = ref<Conversation[]>([])
  const current = ref<Conversation | null>(null)
  const messages = ref<Message[]>([])
  const executions = ref<Execution[]>([])
  const run = ref<RunView | null>(null)
  const sending = ref(false)
  const streamError = ref('')
  const abort = shallowRef<AbortController | null>(null)
  /** 新建普通会话时填的输入变量值，整个会话固定 */
  const newVariables = ref<Record<string, string>>({})
  /**
   * 调试会话发送前调用（Agent 工作台设置）：有未保存的修改时先保存，返回要绑定的草稿 revision。
   * 返回 null 表示不发送（比如保存失败），输入框里的内容会还给用户。
   */
  const debugHook = shallowRef<(() => Promise<number | null>) | null>(null)

  const agent = computed(() => agents.value.find((a) => a.id === (current.value?.agent_id ?? agentId.value)) ?? null)
  const busy = computed(() => sending.value || (!!run.value && isActive(run.value.status)))

  async function loadAgents() {
    agents.value = await agentApi.usable()
    if (!agents.value.some((a) => a.id === agentId.value)) agentId.value = agents.value[0]?.id ?? ''
    pickTeam()
  }
  function pickTeam() {
    const teams = agents.value.find((a) => a.id === agentId.value)?.team_ids ?? []
    if (!teams.includes(teamId.value)) teamId.value = teams[0] ?? ''
  }
  async function loadConversations(keyword = '') {
    conversations.value = (await chatApi.list({ size: 100, ...(keyword ? { keyword } : {}) })).items
  }
  function leave() {
    abort.value?.abort()
    abort.value = null
  }
  function startNew() {
    leave()
    current.value = null
    messages.value = []
    executions.value = []
    run.value = null
    streamError.value = ''
  }
  async function refresh(id: string) {
    const [m, e] = await Promise.all([chatApi.messages(id), chatApi.executions(id)])
    if (current.value?.id !== id) return
    messages.value = m
    executions.value = e
  }
  async function open(c: Conversation) {
    startNew()
    current.value = c
    await refresh(c.id)
    const last = executions.value.at(-1)
    if (last && current.value?.id === c.id) await showRun(last)
  }
  /** 正在跑的接上实时流，跑完的用历史事件还原。 */
  async function showRun(e: Execution) {
    if (isActive(e.status)) return void follow(e)
    const view = replay(e, await executionApi.events(e.id))
    if (current.value?.id === e.conversation_id) run.value = view
  }
  async function follow(e: Execution) {
    leave()
    const controller = new AbortController()
    abort.value = controller
    const view = newRun(e)
    run.value = view
    streamError.value = ''
    try {
      await streamExecution(e.id, (x) => applyEvent(view, x.event, x.data), controller.signal)
    } catch {
      streamError.value = '实时连接中断，请刷新查看结果'
    }
    if (controller.signal.aborted) return
    await refresh(e.conversation_id)
    if (!current.value?.is_test) void loadConversations()
  }
  async function send(content: string) {
    sending.value = true
    try {
      if (!current.value) current.value = await chatApi.create(agentId.value, teamId.value, newVariables.value)
      const r = await chatApi.send(current.value.id, content, await debugRevision())
      messages.value.push(r.message)
      if (current.value.title === '新会话') current.value.title = content.trim().split('\n')[0].slice(0, 40)
      if (!current.value.is_test) void loadConversations()
      void follow(r.execution)
    } finally {
      sending.value = false
    }
  }
  async function rerun() {
    if (!current.value) return
    sending.value = true
    try {
      const e = await chatApi.rerun(current.value.id, await debugRevision())
      const user = messages.value.find((m) => m.id === e.user_message_id)
      messages.value = messages.value.filter((m) => m.seq <= (user?.seq ?? Infinity))
      void follow(e)
    } finally {
      sending.value = false
    }
  }
  /** 普通会话不用 revision；调试会话必须有，拿不到就不发送 */
  async function debugRevision(): Promise<number | undefined> {
    if (!current.value?.is_test) return undefined
    const rev = await debugHook.value?.()
    if (rev == null) throw new Error('没有可调试的草稿 revision')
    return rev
  }
  async function stop() {
    const view = run.value
    if (!view || view.cancelRequested) return
    view.cancelRequested = true
    try {
      await executionApi.cancel(view.executionId)
    } catch {
      view.cancelRequested = false
    }
  }
  async function decide(decision: 'approve' | 'reject') {
    const p = run.value?.pendingApproval
    if (run.value && p) await executionApi.decide(run.value.executionId, p.toolCallId, decision)
  }
  async function rename(c: Conversation, title: string) {
    c.title = (await chatApi.rename(c.id, title)).title
    if (current.value?.id === c.id) current.value.title = c.title
  }
  async function remove(c: Conversation) {
    await chatApi.remove(c.id)
    if (current.value?.id === c.id) startNew()
    await loadConversations()
  }
  return {
    agents, agentId, teamId, conversations, current, messages, executions, run, streamError, agent, busy,
    newVariables, debugHook,
    loadAgents, pickTeam, loadConversations, startNew, open, send, rerun, stop, decide, rename, remove, leave,
  }
})
