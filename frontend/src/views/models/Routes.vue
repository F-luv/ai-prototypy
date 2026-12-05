<script setup lang="ts">
import type { FormInstance } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'
import { modelApi } from '@/api'
import StatusTag from '@/components/StatusTag.vue'
import type { Deployment, ModelRoute } from '@/types'
import { codeRule, confirmThen, required, useDialog } from '@/utils/form'

const rows = ref<ModelRoute[]>([])
const deployments = ref<Deployment[]>([])
const form = ref<FormInstance>()
const editing = ref<ModelRoute | null>(null)
const { visible, saving, submit } = useDialog()
const data = reactive({ code: '', name: '', deployment_id: '', is_default: false, status: 'enabled' })
const reload = async () => { rows.value = await modelApi.routes().catch(() => []) }
onMounted(reload)
async function edit(r: ModelRoute | null) {
  editing.value = r
  deployments.value = (await modelApi.deployments({ size: 100 })).items
  Object.assign(data, r ?? { code: '', name: '', deployment_id: deployments.value[0]?.id ?? '', is_default: false, status: 'enabled' })
  visible.value = true
}
function save() {
  const { name, deployment_id, is_default, status, code } = data
  return submit(form.value, () => (editing.value ? modelApi.updateRoute(editing.value.id, { name, deployment_id, is_default, status }) : modelApi.createRoute({ code, name, deployment_id, is_default })), reload)
}
</script>
<template>
  <div class="toolbar"><span class="muted grow">路由只决定草稿、新发布和调试用哪个模型。已发布的版本锁定了模型，换路由、停用路由都不影响它们。要停掉已发布的 Agent，请停用 Agent、模型或供应商。</span><el-button type="primary" icon="Plus" @click="edit(null)">添加路由</el-button></div>
  <el-table :data="rows" empty-text="暂无数据">
    <el-table-column label="名称" min-width="160"><template #default="{ row }"><b>{{ row.name }}</b> <el-tag v-if="row.is_default" size="small">默认</el-tag><div class="muted mono">{{ row.code }}</div></template></el-table-column>
    <el-table-column label="指向模型" prop="deployment_name" min-width="160" />
    <el-table-column label="状态" width="90"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
    <el-table-column label="操作" width="130"><template #default="{ row }"><el-button link type="primary" @click="edit(row)">编辑</el-button><el-button link type="danger" @click="confirmThen(`删除路由 ${row.name}？`, () => modelApi.deleteRoute(row.id), reload)">删除</el-button></template></el-table-column>
  </el-table>
  <el-dialog v-model="visible" :title="editing ? '编辑路由' : '添加路由'" width="480px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ code: editing ? [] : [required('编码'), codeRule], name: required('名称'), deployment_id: { required: true, message: '请选择模型' } }">
      <el-form-item label="编码" prop="code"><el-input v-model="data.code" :disabled="!!editing" /></el-form-item>
      <el-form-item label="名称" prop="name"><el-input v-model="data.name" /></el-form-item>
      <el-form-item label="指向模型" prop="deployment_id"><el-select v-model="data.deployment_id" no-data-text="请先添加模型"><el-option v-for="d in deployments" :key="d.id" :label="`${d.name}（${d.provider_name}）`" :value="d.id" /></el-select></el-form-item>
      <el-form-item><el-checkbox v-model="data.is_default">设为默认路由</el-checkbox></el-form-item>
      <el-form-item v-if="editing" label="状态"><el-switch v-model="data.status" active-value="enabled" inactive-value="disabled" active-text="启用" /></el-form-item>
      <p v-if="editing" class="muted">停用路由不会停掉已发布的 Agent，它们用的是发布时锁定的模型。</p>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
</template>
