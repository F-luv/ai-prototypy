<script setup lang="ts">
import { ref } from 'vue'
import { systemApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { AuditLog } from '@/types'
import { formatTime } from '@/utils/format'

const outcome = ref('')
const current = ref<AuditLog | null>(null)
const load = (p: Record<string, unknown>) => systemApi.audit({ ...p, ...(outcome.value ? { outcome: outcome.value } : {}) })
</script>
<template>
  <PageTable :load="load" searchable="搜索操作或账号" clickable @row="(r: AuditLog) => (current = r)">
    <template #filters="{ reload }"><el-select v-model="outcome" placeholder="全部结果" clearable style="width: 120px" @change="reload"><el-option label="成功" value="success" /><el-option label="失败" value="failure" /></el-select></template>
    <el-table-column label="时间" width="170"><template #default="{ row }">{{ formatTime(row.created_at) }}</template></el-table-column>
    <el-table-column label="账号" prop="username" width="130" />
    <el-table-column label="操作" min-width="180"><template #default="{ row }"><span class="mono">{{ row.action }}</span></template></el-table-column>
    <el-table-column label="对象" prop="resource_type" width="150" />
    <el-table-column label="结果" width="80"><template #default="{ row }"><StatusTag :status="row.outcome" /></template></el-table-column>
    <el-table-column label="IP" prop="ip" width="140" />
  </PageTable>
  <el-drawer :model-value="!!current" title="审计详情" size="480px" @close="current = null"><pre class="json">{{ JSON.stringify(current, null, 2) }}</pre></el-drawer>
</template>
