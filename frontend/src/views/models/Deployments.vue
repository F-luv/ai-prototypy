<script setup lang="ts">
import { ElMessage, type FormInstance } from 'element-plus'
import { reactive, ref } from 'vue'
import { modelApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Deployment, Provider } from '@/types'
import { confirmThen, required, useDialog } from '@/utils/form'
import { PROVIDERS } from '@/utils/format'

const CAPS: Record<string, string> = { tools: '工具调用', vision: '识图', streaming: '流式输出', long_context: '长上下文', reasoning: '推理' }
const table = ref<{ reload: () => Promise<void> }>()
const form = ref<FormInstance>()
const editing = ref<Deployment | null>(null)
const providers = ref<Provider[]>([])
const testing = ref('')
const { visible, saving, submit } = useDialog()
const data = reactive({ provider_id: '', name: '', model_name: '', model_type: 'chat', capabilities: [] as string[], status: 'enabled' })
const reload = () => void table.value?.reload()
async function edit(d: Deployment | null) {
  editing.value = d
  providers.value = (await modelApi.providers({ size: 100 })).items
  Object.assign(data, d ? { ...d, capabilities: [...d.capabilities] } : { provider_id: providers.value[0]?.id ?? '', name: '', model_name: '', model_type: 'chat', capabilities: ['tools', 'streaming'], status: 'enabled' })
  visible.value = true
}
function save() {
  const { provider_id, status, ...body } = { ...data, provider_id: data.provider_id }
  const fields = { name: body.name, model_name: body.model_name, model_type: body.model_type, capabilities: body.capabilities }
  return submit(form.value, () => (editing.value ? modelApi.updateDeployment(editing.value.id, { ...fields, status }) : modelApi.createDeployment({ ...fields, provider_id })), reload)
}
async function test(d: Deployment) {
  testing.value = d.id
  try {
    const r = await modelApi.testDeployment(d.id)
    if (r.ok) ElMessage.success(`连接成功，用时 ${r.latency_ms} 毫秒`)
    else ElMessage.error(r.message)
    reload()
  } catch { /* 已提示 */ } finally {
    testing.value = ''
  }
}
</script>
<template>
  <PageTable ref="table" :load="modelApi.deployments" searchable="搜索模型">
    <template #actions><el-button type="primary" icon="Plus" @click="edit(null)">添加模型</el-button></template>
    <el-table-column label="名称" min-width="160"><template #default="{ row }"><b>{{ row.name }}</b><div class="muted mono">{{ row.model_name }}</div></template></el-table-column>
    <el-table-column label="供应商" min-width="150"><template #default="{ row }">{{ row.provider_name }}<div class="muted">{{ PROVIDERS[row.provider_type] }}</div></template></el-table-column>
    <el-table-column label="能力" min-width="200"><template #default="{ row }"><el-tag v-for="c in row.capabilities" :key="c" size="small" type="info" style="margin: 0 4px 2px 0">{{ CAPS[c] ?? c }}</el-tag></template></el-table-column>
    <el-table-column label="连通性" min-width="130"><template #default="{ row }"><span v-if="row.last_test_ok == null" class="muted">未测试</span><el-tooltip v-else :content="row.last_test_message ?? ''"><el-tag size="small" :type="row.last_test_ok ? 'success' : 'danger'">{{ row.last_test_ok ? '正常' : '失败' }}</el-tag></el-tooltip></template></el-table-column>
    <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
    <el-table-column label="操作" width="180"><template #default="{ row }"><el-button link type="primary" :loading="testing === row.id" @click="test(row)">测试连接</el-button><el-button link type="primary" @click="edit(row)">编辑</el-button><el-button link type="danger" @click="confirmThen(`删除模型 ${row.name}？`, () => modelApi.deleteDeployment(row.id), reload)">删除</el-button></template></el-table-column>
  </PageTable>
  <el-dialog v-model="visible" :title="editing ? '编辑模型' : '添加模型'" width="520px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ provider_id: { required: true, message: '请选择供应商' }, name: required('名称'), model_name: required('模型名称') }">
      <el-form-item label="供应商" prop="provider_id"><el-select v-model="data.provider_id" :disabled="!!editing" no-data-text="请先添加供应商"><el-option v-for="p in providers" :key="p.id" :label="p.name" :value="p.id" /></el-select></el-form-item>
      <el-form-item label="显示名称" prop="name"><el-input v-model="data.name" /></el-form-item>
      <el-form-item label="模型名称（按供应商文档填写）" prop="model_name"><el-input v-model="data.model_name" placeholder="例如 claude-opus-5-5" /></el-form-item>
      <el-form-item label="类型"><el-radio-group v-model="data.model_type"><el-radio value="chat">对话</el-radio><el-radio value="reasoning">推理</el-radio></el-radio-group></el-form-item>
      <el-form-item label="能力标签"><el-checkbox-group v-model="data.capabilities"><el-checkbox v-for="(v, k) in CAPS" :key="k" :value="k">{{ v }}</el-checkbox></el-checkbox-group></el-form-item>
      <el-form-item v-if="editing" label="状态"><el-switch v-model="data.status" active-value="enabled" inactive-value="disabled" active-text="启用" /></el-form-item>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
</template>
