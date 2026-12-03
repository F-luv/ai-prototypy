<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { ref } from 'vue'
import { agentApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Agent } from '@/types'
import { confirmThen } from '@/utils/form'
import { formatTime, RUNTIMES } from '@/utils/format'
import AgentForm from './AgentForm.vue'
import AgentTest from './AgentTest.vue'
import AgentVersions from './AgentVersions.vue'

const table = ref<{ reload: (reset?: boolean) => Promise<void> }>()
const status = ref('')
const editing = ref<Agent | null>(null)
const formOpen = ref(false)
const testing = ref<Agent | null>(null)
const versions = ref<Agent | null>(null)
const load = (p: Record<string, unknown>) => agentApi.list({ ...p, ...(status.value ? { status: status.value } : {}) })
const reload = () => void table.value?.reload()
function edit(a: Agent | null) {
  editing.value = a
  formOpen.value = true
}
async function publish(a: Agent) {
  try {
    const { value } = await ElMessageBox.prompt('发布后生成不可修改的新版本，用户马上用上。', `发布 ${a.name}`, { inputPlaceholder: '版本说明（可不填）', confirmButtonText: '发布' })
    const v = await agentApi.publish(a.id, value ?? '')
    ElMessage.success(`已发布 v${v.version_no}`)
    reload()
  } catch { /* 取消，或错误已提示 */ }
}
</script>
<template>
  <div class="page">
    <div class="page-head"><h1>Agent 管理</h1><span class="muted">编辑的是草稿，发布后才对用户生效</span></div>
    <div class="card">
      <PageTable ref="table" :load="load" searchable="搜索名称或编码">
        <template #filters="{ reload: r }">
          <el-select v-model="status" placeholder="全部状态" clearable style="width: 130px" @change="r">
            <el-option label="草稿" value="draft" /><el-option label="已发布" value="published" /><el-option label="停用" value="disabled" />
          </el-select>
        </template>
        <template #actions><el-button type="primary" icon="Plus" @click="edit(null)">新建 Agent</el-button></template>
        <el-table-column label="名称" min-width="180"><template #default="{ row }"><b>{{ row.name }}</b><div class="muted mono">{{ row.code }}</div></template></el-table-column>
        <el-table-column label="归属团队" prop="team_name" width="130" />
        <el-table-column label="运行时" width="140"><template #default="{ row }">{{ RUNTIMES[row.runtime_type] }}</template></el-table-column>
        <el-table-column label="工具" width="70"><template #default="{ row }">{{ row.tool_ids.length }}</template></el-table-column>
        <el-table-column label="状态" width="90"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
        <el-table-column label="版本" width="80"><template #default="{ row }"><el-button v-if="row.current_version_no" link type="primary" @click="versions = row">v{{ row.current_version_no }}</el-button><span v-else class="muted">—</span></template></el-table-column>
        <el-table-column label="更新时间" width="170"><template #default="{ row }">{{ formatTime(row.updated_at) }}</template></el-table-column>
        <el-table-column label="操作" width="250" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="edit(row)">编辑</el-button>
            <el-button link type="primary" @click="testing = row">测试</el-button>
            <el-button link type="primary" @click="publish(row)">发布</el-button>
            <el-button v-if="row.status === 'published'" link type="danger" @click="confirmThen(`停用 ${row.name}？用户将不能再使用。`, () => agentApi.disable(row.id), reload)">停用</el-button>
            <el-button v-else-if="row.status === 'disabled'" link type="primary" @click="confirmThen(`重新启用 ${row.name}？`, () => agentApi.enable(row.id), reload)">启用</el-button>
            <el-button v-else link type="danger" @click="confirmThen(`删除 ${row.name}？`, () => agentApi.remove(row.id), reload)">删除</el-button>
          </template>
        </el-table-column>
      </PageTable>
    </div>
    <AgentForm v-model="formOpen" :agent="editing" @saved="reload" />
    <AgentTest v-model="testing" />
    <AgentVersions v-model="versions" />
  </div>
</template>
