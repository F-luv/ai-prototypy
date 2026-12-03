<script setup lang="ts">
import { ElMessage, ElMessageBox, type FormInstance } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'
import { systemApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import { useAuth } from '@/stores/auth'
import type { Role, User, UserDetail } from '@/types'
import { required, useDialog } from '@/utils/form'
import { formatTime } from '@/utils/format'

const auth = useAuth()
const table = ref<{ reload: () => Promise<void> }>()
const form = ref<FormInstance>()
const editing = ref<User | null>(null)
const roles = ref<Role[]>([])
const { visible, saving, submit } = useDialog()
const data = reactive({ username: '', display_name: '', email: '', password: '', role_ids: [] as string[], status: 'active' })
const reload = () => void table.value?.reload()
onMounted(async () => { roles.value = await systemApi.roles().catch(() => []) })
const roleName = (id: string) => roles.value.find((r) => r.id === id)?.name ?? ''
function edit(u: User | null) {
  editing.value = u
  Object.assign(data, u ? { ...u, email: u.email ?? '', password: '', role_ids: [...u.role_ids] } : { username: '', display_name: '', email: '', password: '', role_ids: roles.value.filter((r) => r.code === 'member').map((r) => r.id), status: 'active' })
  visible.value = true
}
function save() {
  const self = editing.value?.id === auth.me?.id
  const body = { display_name: data.display_name, email: data.email || null, ...(self ? {} : { role_ids: data.role_ids }) }
  return submit(form.value, () => (editing.value ? systemApi.updateUser(editing.value.id, { ...body, ...(self ? {} : { status: data.status }) }) : systemApi.createUser({ ...body, username: data.username, password: data.password })), reload)
}
const detail = ref<UserDetail | null>(null)
async function show(u: User) {
  detail.value = await systemApi.userDetail(u.id).catch(() => null)
}
async function reset(u: User) {
  try {
    const { value } = await ElMessageBox.prompt('对方下次登录时必须修改这个密码', `重置 ${u.display_name} 的密码`, { inputType: 'password', inputPlaceholder: '至少 10 位，含字母和数字' })
    await systemApi.resetPassword(u.id, value)
    ElMessage.success('已重置')
  } catch { /* 取消，或错误已提示 */ }
}
</script>
<template>
  <PageTable ref="table" :load="systemApi.users" searchable="搜索账号或姓名">
    <template #actions><el-button type="primary" icon="Plus" @click="edit(null)">新建用户</el-button></template>
    <el-table-column label="账号" prop="username" min-width="120" />
    <el-table-column label="姓名" prop="display_name" min-width="120" />
    <el-table-column label="角色" min-width="180"><template #default="{ row }"><el-tag v-for="r in row.role_ids" :key="r" size="small" type="info" style="margin-right: 4px">{{ roleName(r) }}</el-tag></template></el-table-column>
    <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
    <el-table-column label="最近登录" width="170"><template #default="{ row }">{{ formatTime(row.last_login_at) }}</template></el-table-column>
    <el-table-column label="操作" width="200"><template #default="{ row }"><el-button link type="primary" @click="show(row)">详情</el-button><el-button link type="primary" @click="edit(row)">编辑</el-button><el-button link type="primary" @click="reset(row)">重置密码</el-button></template></el-table-column>
  </PageTable>
  <el-dialog v-model="visible" :title="editing ? '编辑用户' : '新建用户'" width="480px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ username: required('账号'), display_name: required('姓名'), password: editing ? [] : required('初始密码') }">
      <el-form-item label="账号" prop="username"><el-input v-model="data.username" :disabled="!!editing" autocomplete="off" /></el-form-item>
      <el-form-item label="姓名" prop="display_name"><el-input v-model="data.display_name" /></el-form-item>
      <el-form-item label="邮箱"><el-input v-model="data.email" /></el-form-item>
      <el-form-item v-if="!editing" label="初始密码（首次登录必须修改）" prop="password"><el-input v-model="data.password" type="password" autocomplete="new-password" show-password placeholder="至少 10 位，含字母和数字" /></el-form-item>
      <template v-if="editing?.id !== auth.me?.id">
        <el-form-item label="角色"><el-select v-model="data.role_ids" multiple><el-option v-for="r in roles" :key="r.id" :label="r.name" :value="r.id" /></el-select></el-form-item>
        <el-form-item v-if="editing" label="状态"><el-switch v-model="data.status" active-value="active" inactive-value="disabled" active-text="正常" inactive-text="停用" /></el-form-item>
      </template>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
  <el-drawer :model-value="!!detail" :title="detail?.display_name" size="460px" @close="detail = null">
    <el-descriptions v-if="detail" :column="1" border>
      <el-descriptions-item label="账号">{{ detail.username }}</el-descriptions-item>
      <el-descriptions-item label="角色">{{ detail.role_ids.map(roleName).join('、') || '无' }}</el-descriptions-item>
      <el-descriptions-item label="团队">{{ detail.teams.map((t) => `${t.name}（${t.member_role === 'lead' ? '负责人' : '成员'}）`).join('、') || '无' }}</el-descriptions-item>
      <el-descriptions-item label="实际权限"><span class="mono">{{ detail.permissions.join('、') || '无' }}</span></el-descriptions-item>
    </el-descriptions>
  </el-drawer>
</template>
