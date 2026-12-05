<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import MarkdownView from '@/components/MarkdownView.vue'
import StatusTag from '@/components/StatusTag.vue'
import VariableInputs from '@/components/VariableInputs.vue'
import { useChat } from '@/stores/chat'
import { copyText } from '@/utils/clipboard'
import { isActive } from '@/utils/format'

const props = defineProps<{
  panelOpen?: boolean; hideToggle?: boolean
  /** 发送按钮的文字。调试时有未保存的修改，会写成“保存并发送”，明确说明会先保存 */
  sendLabel?: string
  /** 开场白：只在界面上显示，不发给模型。不传就用线上版本的 */
  opening?: string
}>()
const emit = defineEmits<{ togglePanel: [] }>()
const chat = useChat()
const draft = ref('')
const openingText = computed(() => props.opening ?? chat.agent?.opening ?? '')
// 新建普通会话前要填的输入变量（调试会话的变量由工作台在新建调试会话时填）
const askVariables = computed(() => (!chat.current && chat.agent?.variables?.length ? chat.agent.variables : null))
const shownVariables = computed(() => Object.entries(chat.current?.variables ?? {}))
const box = ref<HTMLElement>()
const live = computed(() => (chat.run && isActive(chat.run.status) ? chat.run : null))
const failed = computed(() => (chat.run && ['FAILED', 'CANCELLED'].includes(chat.run.status) ? chat.run : null))
const hint = computed(() => {
  const r = live.value
  if (!r) return ''
  if (r.cancelRequested) return '正在停止，等待执行进程确认…'
  if (r.status === 'QUEUED' || r.status === 'PENDING') return '排队中…'
  if (r.status === 'WAITING_APPROVAL') return ''
  const tool = r.steps.findLast((s) => s.kind === 'tool')
  if (tool?.kind === 'tool' && tool.status === 'RUNNING') return `正在调用工具 ${tool.name}…`
  return r.text ? '' : '正在思考…'
})

async function submit() {
  const text = draft.value.trim()
  if (!text || chat.busy || (!chat.current && !chat.agentId)) return
  draft.value = ''
  try {
    await chat.send(text)
  } catch {
    draft.value = text // 发送失败时把内容还给用户
  }
}
function onKey(e: KeyboardEvent) {
  // 中文输入法选词时的回车不发送
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    void submit()
  }
}
let stick = true
function onScroll() {
  const el = box.value
  if (el) stick = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}
watch([() => chat.messages.length, () => chat.run?.text, () => chat.run?.steps.length, () => chat.run?.status], async ([n], [o]) => {
  if (n !== o) stick = true
  await nextTick()
  if (stick && box.value) box.value.scrollTop = box.value.scrollHeight
})
</script>
<template>
  <section class="chat">
    <header>
      <b class="title">{{ chat.current?.title ?? '新会话' }}</b>
      <span v-if="chat.agent" class="muted">{{ chat.agent.name }}</span>
      <span class="grow" />
      <el-button v-if="!hideToggle" text :icon="panelOpen ? 'DArrowRight' : 'DArrowLeft'" @click="emit('togglePanel')">{{ panelOpen ? '收起' : '执行过程' }}</el-button>
    </header>
    <div ref="box" class="scroll" @scroll.passive="onScroll">
      <div class="col">
        <div v-if="!chat.messages.length && !live" class="welcome">
          <template v-if="chat.agent || chat.current">
            <h2>{{ chat.agent?.name ?? chat.current?.agent_name }}</h2>
            <p class="muted">{{ chat.agent?.description || '输入消息开始对话' }}</p>
            <VariableInputs v-if="askVariables" v-model="chat.newVariables" :defs="askVariables" />
          </template>
          <template v-else>
            <h2>还没有可用的 Agent</h2>
            <p class="muted">请联系管理员，把 Agent 授权给你所在的团队</p>
          </template>
        </div>
        <article v-if="openingText && !chat.messages.length" class="assistant opening" aria-label="开场白">
          <MarkdownView :text="openingText" />
          <div class="muted small">开场白，只在界面上显示，不发给模型</div>
        </article>
        <p v-if="shownVariables.length" class="muted small vars">本会话的输入变量：{{ shownVariables.map(([k, v]) => `${k}=${v}`).join('，') }}</p>
        <article v-for="(m, i) in chat.messages" :key="m.id" :class="m.role">
          <div v-if="m.role === 'user'" class="bubble">{{ m.content }}</div>
          <MarkdownView v-else :text="m.content" />
          <div class="ops">
            <el-button text size="small" icon="CopyDocument" @click="copyText(m.content)">复制</el-button>
            <el-button v-if="m.role === 'assistant' && i === chat.messages.length - 1 && !chat.busy" text size="small" icon="RefreshRight" @click="chat.rerun().catch(() => {})">重新执行</el-button>
          </div>
        </article>
        <article v-if="live" class="assistant" aria-live="polite">
          <MarkdownView v-if="live.text" :text="live.text" />
          <div v-if="hint" class="hint muted"><span class="pulse" />{{ hint }}</div>
          <div v-if="live.pendingApproval" class="approve">
            <span>Agent 想调用工具 <b class="mono">{{ live.pendingApproval.toolName }}</b>，参数见右侧执行过程。是否同意？</span>
            <span>
              <el-button size="small" @click="chat.decide('reject').catch(() => {})">拒绝</el-button>
              <el-button size="small" type="primary" @click="chat.decide('approve').catch(() => {})">同意</el-button>
            </span>
          </div>
        </article>
        <div v-else-if="failed" class="failed">
          <StatusTag :status="failed.status" />
          <span>{{ failed.status === 'CANCELLED' ? '执行已停止' : failed.error || '执行失败' }}</span>
          <el-button text size="small" icon="RefreshRight" @click="chat.rerun().catch(() => {})">重新执行</el-button>
        </div>
        <el-alert v-if="chat.streamError" :title="chat.streamError" type="warning" :closable="false" />
      </div>
    </div>
    <footer>
      <div class="col input">
        <el-input v-model="draft" type="textarea" :autosize="{ minRows: 2, maxRows: 8 }" :disabled="!chat.agent && !chat.current" placeholder="输入消息，回车发送，Shift+回车换行" maxlength="100000" @keydown="onKey" />
        <el-button v-if="live" type="danger" plain icon="VideoPause" :disabled="live.cancelRequested" @click="chat.stop()">{{ live.cancelRequested ? '停止中' : '停止' }}</el-button>
        <el-button v-else type="primary" icon="Promotion" :disabled="!draft.trim() || chat.busy" @click="submit">{{ sendLabel ?? '发送' }}</el-button>
      </div>
    </footer>
  </section>
</template>
<style scoped>
.chat { flex: 1; min-width: 0; display: flex; flex-direction: column; background: var(--panel); height: 100%; }
header { display: flex; align-items: center; gap: 12px; padding: 10px 20px; border-bottom: 1px solid var(--line); min-height: 53px; }
.title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.grow { flex: 1; }
.scroll { flex: 1; overflow: auto; }
.col { max-width: 820px; margin: 0 auto; padding: 20px 24px; }
.welcome { text-align: center; padding-top: 14vh; }
.opening { border-left: 3px solid var(--accent); padding-left: 12px; }
.small { font-size: 12px; }
.vars { margin: 0 0 12px; }
article { margin-bottom: 18px; }
article.user { display: flex; flex-direction: column; align-items: flex-end; }
.bubble { background: var(--accent-soft); padding: 9px 14px; border-radius: 10px 10px 2px 10px; max-width: 80%; white-space: pre-wrap; word-break: break-word; }
.ops { opacity: 0; margin-top: 2px; }
article:hover .ops, .ops:focus-within { opacity: 1; }
.hint { display: flex; align-items: center; gap: 8px; margin-top: 6px; }
.pulse { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); animation: p 1.2s infinite; }
@keyframes p { 50% { opacity: 0.25; } }
.approve { margin-top: 10px; border: 1px solid var(--el-color-warning); border-radius: 8px; padding: 10px 14px; display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.failed { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; border: 1px solid var(--line); border-radius: 8px; padding: 8px 12px; }
footer { border-top: 1px solid var(--line); }
.input { display: flex; gap: 10px; align-items: flex-end; padding-top: 12px; padding-bottom: 14px; }
</style>
