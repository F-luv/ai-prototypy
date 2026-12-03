<script setup lang="ts">
import type { FormInstance } from 'element-plus'
import { reactive, ref } from 'vue'
import { modelApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Provider } from '@/types'
import { confirmThen, required, useDialog } from '@/utils/form'
import { PROVIDERS } from '@/utils/format'

const URLS: Record<string, string> = { anthropic: 'https://api.anthropic.com', openai: 'https://api.openai.com/v1', deepseek: 'https://api.deepseek.com/v1' }
const table = ref<{ reload: () => Promise<void> }>()
const form = ref<FormInstance>()
const editing = ref<Provider | null>(null)
const { visible, saving, submit } = useDialog()
const data = reactive({ name: '', provider_type: 'anthropic', base_url: '', api_key: '', status: 'enabled' })
const reload = () => void table.value?.reload()
function edit(p: Provider | null) {
  editing.value = p
  Object.assign(data, p ? { ...p, api_key: '' } : { name: '', provider_type: 'anthropic', base_url: URLS.anthropic, api_key: '', status: 'enabled' })
  visible.value = true
}
function save() {
  const key = data.api_key ? { api_key: data.api_key } : {}
  const body = { name: data.name, base_url: data.base_url, ...key }
  return submit(form.value, () => editing.value ? modelApi.updateProvider(editing.value.id, { ...body, status: data.status }) : modelApi.createProvider({ ...body, provider_type: data.provider_type }), () => { data.api_key = ''; reload() })
}
</script>
<template>
  <PageTable ref="table" :load="modelApi.providers" searchable="搜索供应商">
    <template #actions><el-button type="primary" icon="Plus" @click="edit(null)">添加供应商</el-button></template>
    <el-table-column label="名称" prop="name" min-width="140" />
    <el-table-column label="类型" width="150"><template #default="{ row }">{{ PROVIDERS[row.provider_type] }}</template></el-table-column>
    <el-table-column label="接口地址" min-width="220"><template #default="{ row }"><span class="mono">{{ row.base_url }}</span></template></el-table-column>
    <el-table-column label="API Key" width="130"><template #default="{ row }"><span v-if="row.has_credential" class="mono">{{ row.api_key_masked }}</span><span v-else class="muted">未配置</span></template></el-table-column>
    <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
    <el-table-column label="操作" width="120"><template #default="{ row }"><el-button link type="primary" @click="edit(row)">编辑</el-button><el-button link type="danger" @click="confirmThen(`删除供应商 ${row.name}？`, () => modelApi.deleteProvider(row.id), reload)">删除</el-button></template></el-table-column>
  </PageTable>
  <el-dialog v-model="visible" :title="editing ? '编辑供应商' : '添加供应商'" width="520px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ name: required('名称'), base_url: required('接口地址') }">
      <el-form-item label="类型"><el-select v-model="data.provider_type" :disabled="!!editing" @change="data.base_url = URLS[data.provider_type] ?? ''"><el-option v-for="(v, k) in PROVIDERS" :key="k" :label="v" :value="k" /></el-select></el-form-item>
      <el-form-item label="名称" prop="name"><el-input v-model="data.name" /></el-form-item>
      <el-form-item label="接口地址" prop="base_url"><el-input v-model="data.base_url" placeholder="主机必须在服务器的出站白名单里" /></el-form-item>
      <el-form-item label="API Key"><el-input v-model="data.api_key" type="password" autocomplete="new-password" :placeholder="editing?.has_credential ? `已保存 ${editing.api_key_masked}，不填则保留；改地址时必须重填` : '加密保存，保存后不能再查看'" /></el-form-item>
      <el-form-item v-if="editing" label="状态"><el-switch v-model="data.status" active-value="enabled" inactive-value="disabled" active-text="启用" /></el-form-item>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
</template>
