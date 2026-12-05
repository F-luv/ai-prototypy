<script setup lang="ts">
import { withImpactConfirm } from '@/utils/impact'
import { ElMessage, ElMessageBox, type FormInstance } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { modelApi, systemApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Deployment, Provider, TeamBrief } from '@/types'
import { confirmThen, required, useDialog } from '@/utils/form'
import { formatTime, PROVIDERS, RUNTIMES } from '@/utils/format'

const CAPS: Record<string, string> = { tools: '工具调用', vision: '识图', streaming: '流式输出', structured_output: '结构化输出', long_context: '长上下文', reasoning: '推理' }
const TESTS = { untested: ['未测试', 'info'], passed: ['正常', 'success'], failed: ['失败', 'danger'], stale: ['需重新测试', 'warning'] } as const
const blank = () => ({
  provider_id: '', name: '', model_name: '', model_type: 'chat', capabilities: ['tools', 'streaming'], scope: 'team', team_ids: [] as string[],
  max_output_tokens: null as number | null, temperature: null as number | null, timeout_seconds: null as number | null,
})
const table = ref<{ reload: () => Promise<void> }>()
const form = ref<FormInstance>()
const editing = ref<Deployment | null>(null)
const providers = ref<Provider[]>([])
const teams = ref<TeamBrief[]>([])
const testing = ref('')
const providerId = ref('')
const status = ref('')
const { visible, saving, submit } = useDialog()
const data = reactive(blank())
const reload = () => void table.value?.reload()
const load = (p: Record<string, unknown>) => modelApi.deployments({ ...p, ...(providerId.value ? { provider_id: providerId.value } : {}), ...(status.value ? { status: status.value } : {}) })
const loadProviders = async () => { providers.value = (await modelApi.providers({ size: 100 }).catch(() => ({ items: [] as Provider[] }))).items }
onMounted(loadProviders)
const noTemperature = computed(() => data.model_type === 'reasoning' || providers.value.find((p) => p.id === data.provider_id)?.api_protocol === 'anthropic_messages')
const capTitle = (d: Deployment, c: string) => ({ true: '已通过测试确认', false: '测试确认不支持' })[String(d.verified_capabilities[c])] ?? '管理员声明，还没验证'
const capType = (d: Deployment, c: string) => (({ true: 'success', false: 'danger' }) as const)[String(d.verified_capabilities[c]) as 'true' | 'false'] ?? 'info'
async function edit(d: Deployment | null) {
  editing.value = d
  ;[, teams.value] = await Promise.all([loadProviders(), systemApi.teamOptions().catch(() => [])])
  Object.assign(data, blank(), d ? Object.fromEntries(Object.keys(blank()).map((k) => [k, (d as unknown as Record<string, unknown>)[k]])) : { provider_id: providers.value[0]?.id ?? '' })
  data.capabilities = [...data.capabilities]
  data.team_ids = [...data.team_ids]
  visible.value = true
}
/**
 * 收回团队授权前的提示（只是提示，不需要确认凭证，不妨碍紧急撤权）：列出会用不了这个模型的 Agent。
 * 授权本来就是每次都现查的，收回后用它的 Agent 会马上被拒绝。返回 false 表示用户选了“先不改”。
 */
async function warnRevoke(d: Deployment): Promise<boolean> {
  const keep = data.scope === 'global' ? null : data.team_ids
  const removed = keep !== null && (d.scope === 'global' || d.team_ids.some((t) => !keep.includes(t)))
  if (!removed) return true
  const users = await modelApi.deploymentUsers(d.id, keep).catch(() => null)
  if (!users || (!users.agents.length && !users.others)) return true
  const names = users.agents.map((a) => a.name).join('、')
  const text = `收回授权后，这些 Agent 会马上用不了这个模型（正在用的会被拒绝）：${names || '你看不到的 Agent'}${names && users.others ? '，还有你看不到的其他 Agent' : ''}。`
  try {
    await ElMessageBox.confirm(text, '收回授权会影响正在用这个模型的 Agent', { type: 'warning', confirmButtonText: '仍然收回', cancelButtonText: '先不改' })
    return true
  } catch {
    return false
  }
}
async function save() {
  const { provider_id, ...fields } = data
  const body = { ...fields, temperature: noTemperature.value ? null : data.temperature }
  const id = editing.value?.id
  if (editing.value && !(await warnRevoke(editing.value))) return
  // 改模型名、类型、温度、输出长度会影响锁定了旧配置的 Agent 版本：先确认影响再改
  const save = () => id
    ? withImpactConfirm((token, silent) => modelApi.updateDeployment(id, { ...body, confirm_token: token }, { silent }))
    : modelApi.createDeployment({ ...body, provider_id })
  return submit(form.value, save, reload)
}
const toggle = (d: Deployment) => {
  const on = d.status === 'enabled'
  return confirmThen(on ? `停用模型 ${d.name}？用它的 Agent 会立即不能用` : `启用模型 ${d.name}？`, () => modelApi.updateDeployment(d.id, { status: on ? 'disabled' : 'enabled' }), reload)
}
async function test(d: Deployment) {
  testing.value = d.id
  try {
    const r = await modelApi.testDeployment(d.id)
    if (r.ok) ElMessage.success(`连接成功，用时 ${r.latency_ms} 毫秒`)
    else ElMessage.error(r.message)
    reload()
  } catch { /* 已提示 */ } finally {
    testing.value = ''
  }
}
</script>
<template>
  <PageTable ref="table" :load="load" searchable="搜索模型">
    <template #filters="{ reload: search }">
      <el-select v-model="providerId" placeholder="全部供应商" clearable style="width: 150px" :value-on-clear="''" @change="search"><el-option v-for="p in providers" :key="p.id" :label="p.name" :value="p.id" /></el-select>
      <el-select v-model="status" placeholder="全部状态" clearable style="width: 110px" :value-on-clear="''" @change="search"><el-option label="启用" value="enabled" /><el-option label="停用" value="disabled" /></el-select>
    </template>
    <template #actions><el-button type="primary" icon="Plus" @click="edit(null)">添加模型</el-button></template>
    <el-table-column label="名称" min-width="160"><template #default="{ row }"><b>{{ row.name }}</b><div class="muted mono">{{ row.model_name }}</div></template></el-table-column>
    <el-table-column label="供应商" min-width="150"><template #default="{ row }">{{ row.provider_name }}<div class="muted">{{ PROVIDERS[row.provider_type] }} · {{ RUNTIMES[row.runtime_type] }}</div></template></el-table-column>
    <el-table-column label="能力" min-width="200"><template #default="{ row }"><el-tag v-for="c in row.capabilities" :key="c" size="small" :type="capType(row, c)" :title="capTitle(row, c)" style="margin: 0 4px 2px 0">{{ CAPS[c] ?? c }}</el-tag></template></el-table-column>
    <el-table-column label="授权范围" width="100"><template #default="{ row }">{{ row.scope === 'global' ? '全部团队' : row.team_ids.length ? `${row.team_ids.length} 个团队` : '未授权' }}</template></el-table-column>
    <el-table-column label="连通性" width="130"><template #default="{ row }"><el-tooltip :disabled="row.test_state === 'untested'" :content="`${row.last_test_message ?? ''}，${formatTime(row.last_test_at)}${row.last_test_latency_ms == null ? '' : `，用时 ${row.last_test_latency_ms} 毫秒`}`"><el-tag size="small" :type="TESTS[row.test_state as keyof typeof TESTS][1]">{{ TESTS[row.test_state as keyof typeof TESTS][0] }}</el-tag></el-tooltip></template></el-table-column>
    <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
    <el-table-column label="操作" width="230"><template #default="{ row }"><el-button link type="primary" :loading="testing === row.id" @click="test(row)">测试连接</el-button><el-button link type="primary" @click="edit(row)">编辑</el-button><el-button link type="primary" @click="toggle(row)">{{ row.status === 'enabled' ? '停用' : '启用' }}</el-button><el-button link type="danger" @click="confirmThen(`删除模型 ${row.name}？`, () => modelApi.deleteDeployment(row.id), reload)">删除</el-button></template></el-table-column>
  </PageTable>
  <el-dialog v-model="visible" :title="editing ? '编辑模型' : '添加模型'" width="520px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ provider_id: { required: true, message: '请选择供应商' }, name: required('名称'), model_name: required('模型名称') }">
      <el-form-item label="供应商" prop="provider_id"><el-select v-model="data.provider_id" :disabled="!!editing" no-data-text="请先添加供应商"><el-option v-for="p in providers" :key="p.id" :label="p.name" :value="p.id" /></el-select></el-form-item>
      <el-form-item label="显示名称" prop="name"><el-input v-model="data.name" /></el-form-item>
      <el-form-item label="模型名称（按供应商文档填写）" prop="model_name"><el-input v-model="data.model_name" placeholder="例如 claude-opus-5-5" /></el-form-item>
      <el-form-item label="类型"><el-radio-group v-model="data.model_type"><el-radio value="chat">对话</el-radio><el-radio value="reasoning">推理</el-radio></el-radio-group></el-form-item>
      <el-form-item label="能力（由你声明，测试连接会验证流式输出和工具调用）"><el-checkbox-group v-model="data.capabilities"><el-checkbox v-for="(v, k) in CAPS" :key="k" :value="k">{{ v }}</el-checkbox></el-checkbox-group></el-form-item>
      <el-form-item label="授权范围"><el-radio-group v-model="data.scope"><el-radio value="team">指定团队</el-radio><el-radio value="global">全部团队</el-radio></el-radio-group></el-form-item>
      <el-form-item v-if="data.scope === 'team'" label="团队"><el-select v-model="data.team_ids" multiple placeholder="没选团队，谁都不能用"><el-option v-for="t in teams" :key="t.id" :label="t.name" :value="t.id" /></el-select></el-form-item>
      <div class="three">
        <el-form-item label="最大输出 Token"><el-input-number v-model="data.max_output_tokens" :min="16" :max="200000" :value-on-clear="null" controls-position="right" placeholder="默认" /></el-form-item>
        <el-form-item label="Temperature"><el-input-number v-model="data.temperature" :min="0" :max="2" :step="0.1" :value-on-clear="null" :disabled="noTemperature" controls-position="right" :placeholder="noTemperature ? '不支持' : '默认'" /></el-form-item>
        <el-form-item label="超时（秒）"><el-input-number v-model="data.timeout_seconds" :min="10" :max="1800" :value-on-clear="null" controls-position="right" placeholder="默认" /></el-form-item>
      </div>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
</template>
<style scoped>
.three { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 0 12px; }
</style>
