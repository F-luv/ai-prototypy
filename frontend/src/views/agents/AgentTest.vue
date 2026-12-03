<script setup lang="ts">
import { watch } from 'vue'
import { chatApi } from '@/api'
import { useChat } from '@/stores/chat'
import type { Agent } from '@/types'
import ChatPanel from '../workbench/ChatPanel.vue'
import RunPanel from '../workbench/RunPanel.vue'

const agent = defineModel<Agent | null>({ required: true })
const chat = useChat()
watch(agent, async (a) => {
  chat.startNew()
  if (!a) return
  try {
    const c = await chatApi.createTest(a.id)
    if (agent.value?.id === a.id) await chat.open(c)
  } catch {
    agent.value = null
  }
})
</script>
<template>
  <el-drawer :model-value="!!agent" :title="`测试草稿：${agent?.name ?? ''}`" size="min(1080px, 92vw)" destroy-on-close @close="agent = null">
    <div v-if="chat.current?.is_test" class="test"><ChatPanel hide-toggle /><RunPanel /></div>
  </el-drawer>
</template>
<style scoped>
.test { display: flex; height: 100%; border: 1px solid var(--line); }
</style>
