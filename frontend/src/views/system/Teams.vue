<script setup lang="ts">
import type { FormInstance } from 'element-plus'
import { reactive, ref } from 'vue'
import { systemApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Member, Team, UserBrief } from '@/types'
import { codeRule, confirmThen, required, useDialog } from '@/utils/form'
import { useAuth } from '@/stores/auth'

const auth = useAuth()
const table = ref<{ reload: () => Promise<void> }>()
const form = ref<FormInstance>()
const editing = ref<Team | null>(null)
const { visible, saving, submit } = useDialog()
const data = reactive({ name: '', code: '', description: '', status: 'active' })
const reload = () => void table.value?.reload()
function edit(t: Team | null) {
  editing.value = t
  Object.assign(data, t ?? { name: '', code: '', description: '', status: 'active' })
  visible.value = true
}
const save = () => submit(form.value, () => (editing.value ? systemApi.updateTeam(editing.value.id, { name: data.name, description: data.description, status: data.status }) : systemApi.createTeam({ name: data.name, code: data.code, description: data.description })), reload)

const team = ref<Team | null>(null)
const members = ref<Member[]>([])
const found = ref<UserBrief[]>([])
const manageAll = auth.can('team:manage')
// 负责人只能调整普通成员；除平台管理员外，谁都不能改自己
const editable = (m: Member) => auth.can('system:admin') || (m.user_id !== auth.me?.id && (manageAll || m.member_role !== 'lead'))
const pick = reactive({ user_id: '', role: 'member' })
async function openMembers(t: Team) {
  team.value = t
  members.value = await systemApi.members(t.id).catch(() => [])
}
async function search(keyword: string) {
  if (auth.can('user:manage')) found.value = (await systemApi.users({ size: 20, ...(keyword ? { keyword } : {}) })).items
  else found.value = keyword ? await systemApi.lookupUser(keyword) : []
}
async function put(userId: string, role: string) {
  if (!team.value || !userId) return
  try {
    await systemApi.putMember(team.value.id, userId, role)
    pick.user_id = ''
    await openMembers(team.value)
    reload()
  } catch { /* 已提示 */ }
}
function remove(m: Member) {
  const t = team.value
  if (t) void confirmThen(`把 ${m.display_name} 移出团队？对方将立刻失去这个团队的 Agent 和会话。`, () => systemApi.removeMember(t.id, m.user_id), () => { void openMembers(t); reload() })
}
</script>
<template>
  <PageTable ref="table" :load="systemApi.teams" searchable="搜索团队">
    <template v-if="manageAll" #actions><el-button type="primary" icon="Plus" @click="edit(null)">新建团队</el-button></template>
    <el-table-column label="团队" min-width="160"><template #default="{ row }"><b>{{ row.name }}</b><div class="muted mono">{{ row.code }}</div></template></el-table-column>
    <el-table-column label="描述" prop="description" min-width="200" show-overflow-tooltip />
    <el-table-column label="成员" prop="member_count" width="80" />
    <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
    <el-table-column label="操作" width="130"><template #default="{ row }"><el-button link type="primary" @click="openMembers(row)">成员</el-button><el-button v-if="manageAll" link type="primary" @click="edit(row)">编辑</el-button></template></el-table-column>
  </PageTable>
  <el-dialog v-model="visible" :title="editing ? '编辑团队' : '新建团队'" width="460px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ name: required('名称'), code: editing ? [] : [required('编码'), codeRule] }">
      <el-form-item label="名称" prop="name"><el-input v-model="data.name" /></el-form-item>
      <el-form-item label="编码" prop="code"><el-input v-model="data.code" :disabled="!!editing" /></el-form-item>
      <el-form-item label="描述"><el-input v-model="data.description" /></el-form-item>
      <el-form-item v-if="editing" label="状态"><el-switch v-model="data.status" active-value="active" inactive-value="disabled" active-text="正常" inactive-text="停用" /></el-form-item>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
  <el-drawer :model-value="!!team" :title="`${team?.name} 的成员`" size="520px" @close="team = null">
    <div class="toolbar">
      <el-select v-model="pick.user_id" filterable remote :remote-method="search" :placeholder="auth.can('user:manage') ? '搜索用户' : '输入完整账号'" style="width: 220px" @focus="search('')"><el-option v-for="u in found" :key="u.id" :label="`${u.display_name}（${u.username}）`" :value="u.id" /></el-select>
      <el-select v-if="manageAll" v-model="pick.role" style="width: 110px"><el-option label="成员" value="member" /><el-option label="负责人" value="lead" /></el-select>
      <el-button type="primary" :disabled="!pick.user_id" @click="put(pick.user_id, pick.role)">加入</el-button>
    </div>
    <el-table :data="members" empty-text="还没有成员">
      <el-table-column label="姓名"><template #default="{ row }">{{ row.display_name }} <span class="muted">{{ row.username }}</span></template></el-table-column>
      <el-table-column label="身份" width="130"><template #default="{ row }"><span v-if="!manageAll || !editable(row)">{{ row.member_role === 'lead' ? '负责人' : '成员' }}</span><el-select v-else :model-value="row.member_role" size="small" @change="(v: string) => put(row.user_id, v)"><el-option label="成员" value="member" /><el-option label="负责人" value="lead" /></el-select></template></el-table-column>
      <el-table-column width="80"><template #default="{ row }"><el-button v-if="editable(row)" link type="danger" @click="remove(row)">移出</el-button></template></el-table-column>
    </el-table>
    <p class="muted">负责人可以看到本团队的执行记录，但看不到对话内容。</p>
  </el-drawer>
</template>
