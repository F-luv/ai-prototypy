<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { chatApi } from '@/api'
import ExecutionDrawer from '@/components/ExecutionDrawer.vue'
import VariableInputs from '@/components/VariableInputs.vue'
import { useChat } from '@/stores/chat'
import type { Agent } from '@/types'
import ChatPanel from '../../workbench/ChatPanel.vue'

/**
 * 工作台右侧的调试。调试的永远是“已保存的草稿”：发送时带上它的 revision，服务器对不上就拒绝。
 * 有未保存的修改时，按钮写着“保存并发送”，先保存（保存失败就不发送），不会悄悄保存。
 * 进来时接着自己在这个 Agent 上最近的调试会话；换 Agent、离开页面都会清掉，不串用别的会话。
 */
const props = defineProps<{
  agent: Agent
  dirty: boolean
  /** 保存草稿，返回新的 revision；失败返回 null */
  save: () => Promise<number | null>
}>()
const chat = useChat()
const askVars = ref(false)
const values = ref<Record<string, string>>({})
const trace = ref<string | null>(null)
const needsInput = computed(() => props.agent.variables.some((v) => v.required && v.default == null))

async function init() {
  chat.startNew()
  askVars.value = false
  chat.debugHook = async () => (props.dirty ? props.save() : props.agent.revision)
  const id = props.agent.id
  const latest = await chatApi.latestTest(id).catch(() => null)
  if (props.agent.id !== id) return
  if (latest) await chat.open(latest)
  else if (!needsInput.value) await chat.open(await chatApi.createTest(id))
  else askVars.value = true
}
/** 新调试会话：变量值要按已保存的草稿检查，所以有未保存的修改先保存 */
async function fresh() {
  if (props.dirty && (await props.save()) === null) return
  if (props.agent.variables.length) {
    chat.startNew()
    askVars.value = true
  } else {
    await chat.open(await chatApi.createTest(props.agent.id))
  }
}
async function start() {
  await chat.open(await chatApi.createTest(props.agent.id, values.value))
  askVars.value = false
}
watch(() => props.agent.id, init, { immediate: true })
onBeforeUnmount(() => {
  chat.debugHook = null
  chat.startNew()
})
</script>
<template>
  <div class="debug">
    <div class="bar">
      <span>调试已保存的草稿 <b>rev {{ agent.revision }}</b></span>
      <el-tag v-if="dirty" type="warning" size="small">有未保存的修改：发送时会先保存</el-tag>
      <span class="grow" />
      <el-button v-if="chat.run" size="small" @click="trace = chat.run.executionId">执行详情</el-button>
      <el-button size="small" @click="fresh">新调试会话</el-button>
    </div>
    <div v-if="askVars" class="ask">
      <h3>开始调试前，填写输入变量</h3>
      <VariableInputs v-model="values" :defs="agent.variables" />
      <el-button type="primary" @click="start">开始调试</el-button>
    </div>
    <ChatPanel v-else hide-toggle :send-label="dirty ? '保存并发送' : '发送'" :opening="agent.opening" />
    <ExecutionDrawer v-model="trace" />
  </div>
</template>
<style scoped>
.debug { display: flex; flex-direction: column; height: 100%; min-height: 0; }
.bar { display: flex; align-items: center; gap: 8px; padding: 6px 12px; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.grow { flex: 1; }
.ask { padding: 20px; text-align: center; }
</style>
