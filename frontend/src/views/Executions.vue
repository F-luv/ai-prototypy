<script setup lang="ts">
import { ref } from 'vue'
import { executionApi } from '@/api'
import ExecutionDrawer from '@/components/ExecutionDrawer.vue'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Execution } from '@/types'
import { formatDuration, formatTime, isActive, STATUS } from '@/utils/format'

const status = ref('')
const current = ref<string | null>(null)
const options = ['QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'COMPLETED', 'FAILED', 'CANCELLED']
const load = (p: Record<string, unknown>) => executionApi.list({ ...p, ...(status.value ? { status: status.value } : {}) })
</script>
<template>
  <div class="page">
    <div class="page-head"><h1>执行监控</h1><span class="muted">点一行查看执行过程</span></div>
    <div class="card">
      <PageTable :load="load" clickable @row="(r: Execution) => (current = r.id)">
        <template #filters="{ reload }"><el-select v-model="status" placeholder="全部状态" clearable style="width: 140px" @change="reload"><el-option v-for="s in options" :key="s" :label="STATUS[s][0]" :value="s" /></el-select></template>
        <el-table-column label="开始时间" width="170"><template #default="{ row }">{{ formatTime(row.start_time ?? row.created_at) }}</template></el-table-column>
        <el-table-column label="Agent" min-width="150"><template #default="{ row }">{{ row.agent_name }} <span class="muted">{{ row.agent_version_no ? `v${row.agent_version_no}` : '测试' }}</span></template></el-table-column>
        <el-table-column label="模型" prop="model_name" min-width="120" />
        <el-table-column label="用户" prop="username" width="110" />
        <el-table-column label="团队" prop="team_name" width="120" />
        <el-table-column label="状态" width="140"><template #default="{ row }"><StatusTag :status="row.status" /> <span v-if="isActive(row.status) && row.cancel_requested_at" class="muted">停止中</span></template></el-table-column>
        <el-table-column label="用时" width="100"><template #default="{ row }">{{ formatDuration(row.duration_ms) }}</template></el-table-column>
        <el-table-column label="Token" width="110"><template #default="{ row }">{{ (row.input_tokens + row.output_tokens).toLocaleString() }}</template></el-table-column>
        <el-table-column label="错误" min-width="160" show-overflow-tooltip><template #default="{ row }"><span class="muted">{{ row.error_message }}</span></template></el-table-column>
      </PageTable>
    </div>
    <ExecutionDrawer v-model="current" />
  </div>
</template>
