<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { agentApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Agent } from '@/types'
import { confirmThen } from '@/utils/form'
import { formatTime, RUNTIMES } from '@/utils/format'
import AgentCopy from './AgentCopy.vue'
import AgentCreate from './AgentCreate.vue'
import AgentPublish from './AgentPublish.vue'
import AgentVersions from './AgentVersions.vue'

const table = ref<{ reload: (reset?: boolean) => Promise<void> }>()
const status = ref('')
const router = useRouter()
const creating = ref(false)
const copying = ref<Agent | null>(null)
const versions = ref<Agent | null>(null)
const publishing = ref<Agent | null>(null)
const load = (p: Record<string, unknown>) => agentApi.list({ ...p, ...(status.value ? { status: status.value } : {}) })
const reload = () => void table.value?.reload()
/** 编辑、测试都在 Agent 工作台里做 */
const open = (a: Agent, tab = '') => router.push({ path: `/agents/${a.id}`, query: tab ? { tab } : {} })
const archive = (a: Agent) => confirmThen(`归档 ${a.name}？归档后用户不能再用，也不能编辑和发布。历史会话、执行记录和版本都会保留，以后可以取消归档。`, () => agentApi.archive(a.id), reload, '已归档')
const unarchive = (a: Agent) => confirmThen(`取消归档 ${a.name}？取消后是停用状态，确认没问题后要再手动启用。`, () => agentApi.unarchive(a.id), reload, '已取消归档，当前是停用状态')
</script>
<template>
  <div class="page">
    <div class="page-head"><h1>Agent 管理</h1><span class="muted">编辑的是草稿，发布后生成新版本；启用后用户才能用</span></div>
    <div class="card">
      <PageTable ref="table" :load="load" searchable="搜索名称或编码">
        <template #filters="{ reload: r }">
          <el-select v-model="status" placeholder="全部状态" clearable style="width: 130px" @change="r">
            <el-option label="草稿" value="draft" /><el-option label="启用" value="enabled" /><el-option label="停用" value="disabled" /><el-option label="已归档" value="archived" />
          </el-select>
        </template>
        <template #actions><el-button type="primary" icon="Plus" @click="creating = true">新建 Agent</el-button></template>
        <el-table-column label="名称" min-width="180"><template #default="{ row }"><el-button link type="primary" class="name" @click="open(row)"><b>{{ row.name }}</b></el-button><div class="muted mono">{{ row.code }}</div></template></el-table-column>
        <el-table-column label="归属团队" prop="team_name" width="130" />
        <el-table-column label="运行时" width="140"><template #default="{ row }">{{ RUNTIMES[row.runtime_type] }}</template></el-table-column>
        <el-table-column label="工具" width="70"><template #default="{ row }">{{ row.tool_ids.length }}</template></el-table-column>
        <el-table-column label="状态" width="90"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
        <el-table-column label="线上版本" width="150">
          <template #default="{ row }">
            <el-button v-if="row.current_version_no" link type="primary" @click="versions = row">v{{ row.current_version_no }}</el-button>
            <span v-else class="muted">未发布</span>
            <div v-if="row.model_changed"><el-tag type="danger" size="small" title="线上版本锁定的模型配置改过，不能再运行">模型已改，要重新发布</el-tag></div>
            <div v-else-if="row.current_version_no && row.has_unpublished_changes"><el-tag type="warning" size="small">有未发布的修改</el-tag></div>
          </template>
        </el-table-column>
        <el-table-column label="更新时间" width="170"><template #default="{ row }">{{ formatTime(row.updated_at) }}</template></el-table-column>
        <el-table-column label="操作" width="340" fixed="right">
          <template #default="{ row }">
            <template v-if="row.status === 'archived'">
              <el-button link type="primary" @click="unarchive(row)">取消归档</el-button>
            </template>
            <template v-else>
              <el-button link type="primary" @click="open(row)">编辑</el-button>
              <el-button link type="primary" @click="open(row, 'debug')">测试</el-button>
              <el-button link type="primary" @click="publishing = row">发布</el-button>
              <el-button v-if="row.status === 'enabled'" link type="danger" @click="confirmThen(`停用 ${row.name}？用户将不能再使用。`, () => agentApi.disable(row.id), reload)">停用</el-button>
              <el-button v-if="row.status === 'disabled'" link type="primary" @click="confirmThen(`启用 ${row.name}？启用前会检查线上版本的模型、密钥、工具和授权。`, () => agentApi.enable(row.id), reload, '已启用')">启用</el-button>
              <el-button link @click="copying = row">复制</el-button>
              <el-button v-if="row.status === 'draft'" link type="danger" @click="confirmThen(`删除 ${row.name}？`, () => agentApi.remove(row.id), reload)">删除</el-button>
              <el-button v-else link @click="archive(row)">归档</el-button>
            </template>
          </template>
        </el-table-column>
      </PageTable>
    </div>
    <AgentCreate v-model="creating" />
    <AgentCopy v-model="copying" />
    <AgentVersions v-model="versions" @changed="reload" />
    <AgentPublish v-model="publishing" @published="reload" />
  </div>
</template>
