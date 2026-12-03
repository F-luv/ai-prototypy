<script setup lang="ts">
import type { FormInstance } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'
import { systemApi } from '@/api'
import type { Permission, Role } from '@/types'
import { confirmThen, required, useDialog } from '@/utils/form'

const rows = ref<Role[]>([])
const perms = ref<Permission[]>([])
const form = ref<FormInstance>()
const editing = ref<Role | null>(null)
const { visible, saving, submit } = useDialog()
const data = reactive({ code: '', name: '', description: '', permissions: [] as string[] })
const reload = async () => { rows.value = await systemApi.roles().catch(() => []) }
onMounted(async () => { await reload(); perms.value = await systemApi.permissions().catch(() => []) })
function edit(r: Role | null) {
  editing.value = r
  Object.assign(data, r ? { ...r, permissions: [...r.permissions] } : { code: '', name: '', description: '', permissions: [] })
  visible.value = true
}
function save() {
  const { name, description, permissions, code } = data
  return submit(form.value, () => (editing.value ? systemApi.updateRole(editing.value.id, { name, description, permissions }) : systemApi.createRole({ code, name, description, permissions })), reload)
}
</script>
<template>
  <div class="toolbar"><span class="grow" /><el-button type="primary" icon="Plus" @click="edit(null)">新建角色</el-button></div>
  <el-table :data="rows">
    <el-table-column label="角色" width="180"><template #default="{ row }"><b>{{ row.name }}</b> <el-tag v-if="row.is_system" size="small" type="info">内置</el-tag><div class="muted mono">{{ row.code }}</div></template></el-table-column>
    <el-table-column label="权限"><template #default="{ row }"><el-tag v-for="p in row.permissions" :key="p" size="small" type="info" style="margin: 0 4px 4px 0">{{ perms.find((x) => x.code === p)?.name ?? p }}</el-tag></template></el-table-column>
    <el-table-column label="操作" width="120"><template #default="{ row }"><template v-if="!row.is_system"><el-button link type="primary" @click="edit(row)">编辑</el-button><el-button link type="danger" @click="confirmThen(`删除角色 ${row.name}？`, () => systemApi.deleteRole(row.id), reload)">删除</el-button></template></template></el-table-column>
  </el-table>
  <el-dialog v-model="visible" :title="editing ? '编辑角色' : '新建角色'" width="560px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ name: required('名称'), code: editing ? [] : [required('编码'), { pattern: /^[a-z][a-z0-9_]{2,49}$/, message: '小写字母开头，至少 3 位' }] }">
      <el-form-item label="编码" prop="code"><el-input v-model="data.code" :disabled="!!editing" /></el-form-item>
      <el-form-item label="名称" prop="name"><el-input v-model="data.name" /></el-form-item>
      <el-form-item label="权限（不能授予自己没有的权限）"><el-checkbox-group v-model="data.permissions"><el-checkbox v-for="p in perms" :key="p.code" :value="p.code">{{ p.name }}</el-checkbox></el-checkbox-group></el-form-item>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
</template>
