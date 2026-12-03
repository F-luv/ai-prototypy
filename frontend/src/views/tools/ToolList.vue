<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'
import { systemApi, toolApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import { useAuth } from '@/stores/auth'
import type { TeamBrief, Tool, ToolCallBrief } from '@/types'
import { formatDuration, formatTime } from '@/utils/format'

const auth = useAuth()
const table = ref<{ reload: () => Promise<void> }>()
const enabled = ref<boolean | ''>('')
const teams = ref<TeamBrief[]>([])
const current = ref<Tool | null>(null)
const calls = ref<ToolCallBrief[]>([])
const saving = ref(false)
const data = reactive({ enabled: false, permission_policy: 'allow', scope: 'team', team_ids: [] as string[] })
onMounted(async () => { teams.value = await systemApi.teamOptions().catch(() => []) })
const load = (p: Record<string, unknown>) => toolApi.tools({ ...p, ...(enabled.value === '' ? {} : { enabled: enabled.value }) })
async function open(t: Tool) {
  current.value = t
  Object.assign(data, { enabled: t.enabled, permission_policy: t.permission_policy, scope: t.scope, team_ids: [...t.team_ids] })
  calls.value = auth.can('execution:view_all') ? (await toolApi.toolCalls(t.id, { size: 20 }).catch(() => ({ items: [] as ToolCallBrief[] }))).items : []
}
async function save() {
  if (!current.value) return
  saving.value = true
  try {
    await toolApi.updateTool(current.value.id, { ...data })
    ElMessage.success('已保存，立即生效')
    current.value = null
    await table.value?.reload()
  } catch { /* 已提示 */ } finally {
    saving.value = false
  }
}
</script>
<template>
  <PageTable ref="table" :load="load" searchable="搜索工具" clickable @row="open">
    <template #filters="{ reload }"><el-select v-model="enabled" placeholder="全部" clearable style="width: 110px" :value-on-clear="''" @change="reload"><el-option label="已启用" :value="true" /><el-option label="未启用" :value="false" /></el-select></template>
    <el-table-column label="工具" min-width="180"><template #default="{ row }"><b class="mono">{{ row.tool_name }}</b><div class="muted">{{ row.server_name }}</div></template></el-table-column>
    <el-table-column label="说明" prop="description" min-width="220" show-overflow-tooltip />
    <el-table-column label="授权范围" width="130"><template #default="{ row }">{{ row.scope === 'global' ? '全部团队' : `${row.team_ids.length} 个团队` }}</template></el-table-column>
    <el-table-column label="策略" width="100"><template #default="{ row }">{{ { allow: '直接执行', confirm: '需确认', deny: '禁止' }[row.permission_policy as string] }}</template></el-table-column>
    <el-table-column label="状态" width="90"><template #default="{ row }"><el-tag v-if="!row.available" size="small" type="danger">已失效</el-tag><StatusTag v-else :status="row.enabled ? 'enabled' : 'disabled'" /></template></el-table-column>
  </PageTable>
  <el-drawer :model-value="!!current" :title="current?.tool_name" size="600px" @close="current = null">
    <template v-if="current">
      <p>{{ current.description }}</p>
      <el-form label-position="top">
        <el-form-item label="启用"><el-switch v-model="data.enabled" /></el-form-item>
        <el-form-item label="执行策略"><el-radio-group v-model="data.permission_policy"><el-radio value="allow">直接执行</el-radio><el-radio value="confirm">每次由用户确认</el-radio><el-radio value="deny">禁止</el-radio></el-radio-group></el-form-item>
        <el-form-item label="授权范围"><el-radio-group v-model="data.scope"><el-radio value="team">指定团队</el-radio><el-radio value="global">全部团队</el-radio></el-radio-group></el-form-item>
        <el-form-item v-if="data.scope === 'team'" label="团队"><el-select v-model="data.team_ids" multiple placeholder="没有团队能用"><el-option v-for="t in teams" :key="t.id" :label="t.name" :value="t.id" /></el-select></el-form-item>
      </el-form>
      <p class="muted">输入参数</p><pre class="json">{{ JSON.stringify(current.input_schema, null, 2) }}</pre>
      <template v-if="current.output_schema"><p class="muted">输出结构</p><pre class="json">{{ JSON.stringify(current.output_schema, null, 2) }}</pre></template>
      <template v-if="auth.can('execution:view_all')">
        <p class="muted">最近 20 次调用</p>
        <el-table :data="calls" size="small" empty-text="还没有调用"><el-table-column label="时间" width="160"><template #default="{ row }">{{ formatTime(row.created_at) }}</template></el-table-column><el-table-column label="状态" width="90"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column><el-table-column label="用时" width="90"><template #default="{ row }">{{ formatDuration(row.duration_ms) }}</template></el-table-column><el-table-column label="错误" prop="error_message" show-overflow-tooltip /></el-table>
      </template>
    </template>
    <template #footer><el-button @click="current = null">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-drawer>
</template>
