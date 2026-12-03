<script setup lang="ts">
import type { FormInstance } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'
import { skillApi, systemApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Skill, TeamBrief } from '@/types'
import { codeRule, confirmThen, required, useDialog } from '@/utils/form'
import { formatTime } from '@/utils/format'

const table = ref<{ reload: () => Promise<void> }>()
const form = ref<FormInstance>()
const editing = ref<Skill | null>(null)
const teams = ref<TeamBrief[]>([])
const { visible, saving, submit } = useDialog()
const data = reactive({ code: '', name: '', description: '', scope: 'team', team_ids: [] as string[], instructions: '', status: 'enabled' })
const reload = () => void table.value?.reload()
onMounted(async () => { teams.value = await systemApi.teamOptions().catch(() => []) })
function edit(s: Skill | null) {
  editing.value = s
  Object.assign(data, s ? { ...s, team_ids: [...s.team_ids] } : { code: '', name: '', description: '', scope: 'team', team_ids: [], instructions: '', status: 'enabled' })
  visible.value = true
}
function save() {
  const { name, description, scope, team_ids, instructions, status, code } = data
  const body = { name, description, scope, team_ids, instructions }
  return submit(form.value, () => (editing.value ? skillApi.update(editing.value.id, { ...body, status }) : skillApi.create({ ...body, code })), reload)
}
</script>
<template>
  <div class="page">
    <div class="page-head"><h1>Skills 管理</h1><span class="muted">可复用的操作说明。Agent 发布时，当前版本会固定到 Agent 版本里</span></div>
    <div class="card">
      <PageTable ref="table" :load="skillApi.list" searchable="搜索 Skill">
        <template #actions><el-button type="primary" icon="Plus" @click="edit(null)">新建 Skill</el-button></template>
        <el-table-column label="名称" min-width="160"><template #default="{ row }"><b>{{ row.name }}</b><div class="muted mono">{{ row.code }}</div></template></el-table-column>
        <el-table-column label="描述" prop="description" min-width="200" show-overflow-tooltip />
        <el-table-column label="版本" width="80"><template #default="{ row }">v{{ row.version_no }}</template></el-table-column>
        <el-table-column label="授权" width="110"><template #default="{ row }">{{ row.scope === 'global' ? '全部团队' : `${row.team_ids.length} 个团队` }}</template></el-table-column>
        <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
        <el-table-column label="更新时间" width="170"><template #default="{ row }">{{ formatTime(row.updated_at) }}</template></el-table-column>
        <el-table-column label="操作" width="120"><template #default="{ row }"><el-button link type="primary" @click="edit(row)">编辑</el-button><el-button link type="danger" @click="confirmThen(`删除 ${row.name}？`, () => skillApi.remove(row.id), reload)">删除</el-button></template></el-table-column>
      </PageTable>
    </div>
    <el-dialog v-model="visible" :title="editing ? '编辑 Skill' : '新建 Skill'" width="640px">
      <el-form ref="form" :model="data" label-position="top" :rules="{ code: editing ? [] : [required('编码'), codeRule], name: required('名称'), instructions: required('说明内容') }">
        <el-form-item label="编码" prop="code"><el-input v-model="data.code" :disabled="!!editing" /></el-form-item>
        <el-form-item label="名称" prop="name"><el-input v-model="data.name" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="data.description" /></el-form-item>
        <el-form-item label="说明内容（修改后自动生成新版本）" prop="instructions"><el-input v-model="data.instructions" type="textarea" :autosize="{ minRows: 8, maxRows: 18 }" /></el-form-item>
        <el-form-item label="授权范围"><el-radio-group v-model="data.scope"><el-radio value="team">指定团队</el-radio><el-radio value="global">全部团队</el-radio></el-radio-group></el-form-item>
        <el-form-item v-if="data.scope === 'team'" label="团队"><el-select v-model="data.team_ids" multiple><el-option v-for="t in teams" :key="t.id" :label="t.name" :value="t.id" /></el-select></el-form-item>
        <el-form-item v-if="editing" label="状态"><el-switch v-model="data.status" active-value="enabled" inactive-value="disabled" active-text="启用" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
    </el-dialog>
  </div>
</template>
