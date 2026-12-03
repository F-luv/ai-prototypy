<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { executionApi } from '@/api'
import StatusTag from '@/components/StatusTag.vue'
import { useChat } from '@/stores/chat'
import type { ToolCall } from '@/types'
import { formatDuration, RUNTIMES } from '@/utils/format'

const chat = useChat()
const execution = computed(() => chat.executions.find((e) => e.id === chat.run?.executionId))
const total = computed(() => chat.executions.reduce((n, e) => n + e.input_tokens + e.output_tokens, 0))

// 等待确认时，把参数显示给用户看
const pending = ref<ToolCall | null>(null)
watch(() => chat.run?.pendingApproval?.toolCallId, async (id) => {
  pending.value = null
  if (!id || !chat.run) return
  const calls = await executionApi.toolCalls(chat.run.executionId).catch(() => [])
  pending.value = calls.find((c) => c.id === id) ?? null
})
</script>
<template>
  <aside aria-label="执行过程">
    <section v-if="chat.agent">
      <h3>当前 Agent</h3>
      <dl>
        <dt>名称</dt><dd>{{ chat.agent.name }} <span class="muted">v{{ chat.agent.version_no }}</span></dd>
        <dt>模型</dt><dd>{{ chat.agent.model_name }}</dd>
        <dt>运行时</dt><dd>{{ RUNTIMES[chat.agent.runtime_type] ?? chat.agent.runtime_type }}</dd>
        <dt>工具</dt>
        <dd><span v-if="!chat.agent.tool_names.length" class="muted">无</span><el-tag v-for="t in chat.agent.tool_names" :key="t" size="small" type="info" class="t">{{ t }}</el-tag></dd>
      </dl>
    </section>
    <section>
      <h3>执行步骤 <StatusTag v-if="chat.run" :status="chat.run.status" /></h3>
      <p v-if="!chat.run" class="muted">发送消息后显示执行过程</p>
      <ol v-else class="steps">
        <li v-for="(s, i) in chat.run.steps" :key="i">
          <template v-if="s.kind === 'tool'">
            <div class="line"><el-icon><SetUp /></el-icon><b class="mono">{{ s.name }}</b><StatusTag :status="s.status" /></div>
            <div v-if="s.duration != null" class="muted small">用时 {{ formatDuration(s.duration) }}</div>
            <pre v-if="s.summary" class="json">{{ s.summary }}</pre>
            <pre v-if="pending && pending.id === s.id" class="json">{{ JSON.stringify(pending.arguments, null, 2) }}</pre>
          </template>
          <div v-else class="line"><el-icon><component :is="s.kind === 'note' ? 'ChatLineRound' : 'Opportunity'" /></el-icon><span>{{ s.text }}</span></div>
        </li>
        <li v-if="!chat.run.steps.length" class="muted">没有中间步骤</li>
      </ol>
    </section>
    <section v-if="chat.run">
      <h3>Token 用量</h3>
      <dl>
        <dt>本次输入</dt><dd>{{ chat.run.inputTokens.toLocaleString() }}</dd>
        <dt>本次输出</dt><dd>{{ chat.run.outputTokens.toLocaleString() }}</dd>
        <dt>模型调用</dt><dd>{{ chat.run.modelCalls }} 次</dd>
        <dt v-if="execution?.duration_ms">用时</dt><dd v-if="execution?.duration_ms">{{ formatDuration(execution.duration_ms) }}</dd>
        <dt>会话累计</dt><dd>{{ total.toLocaleString() }}</dd>
      </dl>
      <p class="muted small mono">{{ chat.run.executionId }}</p>
    </section>
  </aside>
</template>
<style scoped>
aside { width: 290px; flex-shrink: 0; border-left: 1px solid var(--line); background: var(--panel-2); overflow: auto; padding: 14px 16px; }
section { padding-bottom: 14px; margin-bottom: 14px; border-bottom: 1px solid var(--line); }
section:last-child { border: 0; }
h3 { font-size: 13px; margin: 0 0 8px; display: flex; align-items: center; gap: 8px; }
dl { display: grid; grid-template-columns: 68px 1fr; gap: 4px 8px; margin: 0; }
dt { color: var(--muted); }
dd { margin: 0; word-break: break-word; font-variant-numeric: tabular-nums; }
.t { margin: 0 4px 4px 0; }
.steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.line { display: flex; align-items: center; gap: 6px; }
.small { font-size: 12px; }
.json { max-height: 140px; margin-top: 4px; }
</style>
