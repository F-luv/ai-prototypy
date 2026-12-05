<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { ref, watch } from 'vue'
import { executionApi } from '@/api'
import { useAuth } from '@/stores/auth'
import type { ExecEvent, Execution, ModelCall, ToolCall } from '@/types'
import { formatDuration, formatTime, isActive, RUNTIMES, STATUS } from '@/utils/format'
import MarkdownView from './MarkdownView.vue'
import StatusTag from './StatusTag.vue'

const id = defineModel<string | null>({ required: true })
const auth = useAuth()
const e = ref<Execution | null>(null)
const tools = ref<ToolCall[]>([])
const models = ref<ModelCall[]>([])
const events = ref<ExecEvent[]>([])
const tab = ref('tools')
async function load() {
  if (!id.value) return
  const cur = id.value
  try {
    const all = await Promise.all([executionApi.detail(cur), executionApi.toolCalls(cur), executionApi.modelCalls(cur), executionApi.events(cur)])
    if (id.value === cur) [e.value, tools.value, models.value, events.value] = all
  } catch {
    id.value = null
  }
}
watch(id, () => { e.value = null; void load() })
/** 没有模型配置记录时说清楚原因，不编造。开跑前核对通过才记录，所以没开跑或开跑前被拦下的都没有 */
const noTrace = (x: Execution) => (isActive(x.status)
  ? '还没开跑：开跑前核对完模型配置才记录'
  : '没有记录：2.3.2 之前的执行不记这一项；开跑前就被拦下的执行没有调用模型，也不记')
/** Agent 覆盖了哪些参数、实际发送的值。没覆盖的沿用模型中心的配置 */
function params(x: Execution): string {
  const t = x.model_trace as { agent_params?: Record<string, number>; effective_params?: Record<string, number | null> } | null
  const own = Object.keys(t?.agent_params ?? {})
  const sent = Object.entries(t?.effective_params ?? {}).filter(([, v]) => v != null)
  if (!sent.length) return ''
  const name = (k: string) => ({ temperature: 'Temperature', max_output_tokens: '最大输出' })[k] ?? k
  return '实际发送：' + sent.map(([k, v]) => `${name(k)} ${v}${own.includes(k) ? '（Agent 设置）' : '（模型配置）'}`).join('，')
}
async function cancel() {
  if (!e.value) return
  try {
    ElMessage.info((await executionApi.cancel(e.value.id)).message)
    await load()
  } catch { /* 已提示 */ }
}
function describe(x: ExecEvent): string {
  const p = x.payload
  if (x.event_type === 'status') return `状态变为 ${STATUS[String(p.status)]?.[0] ?? p.status}` + (p.error_message ? `：${p.error_message}` : '')
  if (x.event_type === 'tool_call') return `工具 ${p.tool_name}：${STATUS[String(p.status)]?.[0] ?? p.status}`
  if (x.event_type === 'model_call') return `模型 ${p.model_name}：输入 ${p.input_tokens}，输出 ${p.output_tokens}`
  return String(p.label ?? p.text ?? '中间说明')
}
</script>
<template>
  <el-drawer :model-value="!!id" title="执行详情" size="680px" @close="id = null">
    <div v-if="e" class="body">
      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="状态"><StatusTag :status="e.status" /> <span v-if="isActive(e.status) && e.cancel_requested_at" class="muted">已请求取消</span></el-descriptions-item>
        <el-descriptions-item label="用时">{{ formatDuration(e.duration_ms) }}</el-descriptions-item>
        <el-descriptions-item label="Agent">{{ e.agent_name }} {{ e.agent_version_no ? `v${e.agent_version_no}` : e.draft_revision != null ? `（调试草稿 rev ${e.draft_revision}）` : '（测试）' }}</el-descriptions-item>
        <el-descriptions-item label="模型">{{ e.model_name }}（{{ RUNTIMES[e.runtime_type] }}）</el-descriptions-item>
        <el-descriptions-item label="用户">{{ e.username }}</el-descriptions-item>
        <el-descriptions-item label="团队">{{ e.team_name }}</el-descriptions-item>
        <el-descriptions-item label="开始">{{ formatTime(e.start_time) }}</el-descriptions-item>
        <el-descriptions-item label="结束">{{ formatTime(e.end_time) }}</el-descriptions-item>
        <el-descriptions-item label="Token">输入 {{ e.input_tokens }}，输出 {{ e.output_tokens }}</el-descriptions-item>
        <el-descriptions-item label="底层停止确认">{{ formatTime(e.terminated_at) }}</el-descriptions-item>
        <el-descriptions-item label="实际配置" :span="2">
          <template v-if="e.model_trace">
            {{ e.model_trace.model_name }} · {{ e.model_trace.api_protocol }} · 超时 {{ e.model_trace.timeout_seconds }} 秒
            · 配置指纹 <span class="mono">{{ String(e.model_trace.fingerprint).slice(0, 12) }}</span>
            <div v-if="e.model_trace.base_url" class="muted mono">{{ e.model_trace.base_url }}</div>
            <div v-if="params(e)">{{ params(e) }}</div>
            <div class="muted">开跑前核对过、交给运行时的配置。有没有真的调用模型，看下面的“模型调用”</div>
          </template>
          <span v-else class="muted">{{ noTrace(e) }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="执行 ID" :span="2"><span class="mono">{{ e.id }}</span></el-descriptions-item>
      </el-descriptions>
      <el-alert v-if="e.error_message" :title="`${e.error_code}：${e.error_message}`" type="error" :closable="false" show-icon />
      <div class="toolbar">
        <el-button icon="Refresh" @click="load">刷新</el-button>
        <el-button v-if="isActive(e.status) && (e.is_owner || auth.can('system:admin'))" type="danger" plain :disabled="!!e.cancel_requested_at" @click="cancel">取消执行</el-button>
      </div>
      <el-tabs v-model="tab">
        <el-tab-pane :label="`工具调用 (${tools.length})`" name="tools">
          <el-empty v-if="!tools.length" description="没有调用工具" :image-size="60" />
          <el-collapse v-else>
            <el-collapse-item v-for="t in tools" :key="t.id" :name="t.id">
              <template #title><b class="mono">{{ t.server_code ? `${t.server_code} / ` : '' }}{{ t.tool_name }}</b>&nbsp;<StatusTag :status="t.status" />&nbsp;<span class="muted">{{ formatDuration(t.duration_ms) }}</span></template>
              <template v-if="e.content_visible">
                <p class="muted">参数</p><pre class="json">{{ JSON.stringify(t.arguments, null, 2) }}</pre>
                <p class="muted">{{ t.error_message ? '错误' : '结果' }}</p><pre class="json">{{ t.error_message ?? t.result ?? '—' }}</pre>
              </template>
              <p v-else class="muted">{{ t.error_message ? `${t.error_message}。` : '' }}参数和结果只有本人能看</p>
            </el-collapse-item>
          </el-collapse>
        </el-tab-pane>
        <el-tab-pane :label="`模型调用 (${models.length})`" name="models">
          <el-table :data="models" size="small" empty-text="没有模型调用">
            <el-table-column label="模型" prop="model_name" min-width="140" />
            <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
            <el-table-column label="输入" prop="input_tokens" width="70" />
            <el-table-column label="输出" prop="output_tokens" width="70" />
            <el-table-column label="缓存读" prop="cache_read_tokens" width="80" />
            <el-table-column label="用时" width="100"><template #default="{ row }">{{ formatDuration(row.duration_ms) }}</template></el-table-column>
          </el-table>
        </el-tab-pane>
        <el-tab-pane :label="`事件 (${events.length})`" name="events">
          <el-timeline><el-timeline-item v-for="x in events" :key="x.seq" :timestamp="formatTime(x.created_at)">{{ describe(x) }}</el-timeline-item></el-timeline>
        </el-tab-pane>
        <el-tab-pane v-if="e.content_visible && e.result" label="结果" name="result"><MarkdownView :text="e.result" /></el-tab-pane>
      </el-tabs>
    </div>
  </el-drawer>
</template>
<style scoped>
.body { display: flex; flex-direction: column; gap: 12px; }
</style>
