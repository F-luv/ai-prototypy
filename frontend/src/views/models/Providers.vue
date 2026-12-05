<script setup lang="ts">
import { withImpactConfirm } from '@/utils/impact'
import type { FormInstance } from 'element-plus'
import { computed, reactive, ref } from 'vue'
import { modelApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { Provider } from '@/types'
import { confirmThen, required, useDialog } from '@/utils/form'
import { PROTOCOLS, PROVIDERS } from '@/utils/format'

const URLS: Record<string, string> = { anthropic: 'https://api.anthropic.com', openai: 'https://api.openai.com/v1', deepseek: 'https://api.deepseek.com/v1' }
const table = ref<{ reload: () => Promise<void> }>()
const form = ref<FormInstance>()
const editing = ref<Provider | null>(null)
const { visible, saving, submit } = useDialog()
const data = reactive({ name: '', provider_type: 'anthropic', base_url: '', api_key: '' })
const type = ref('')
const status = ref('')
const reload = () => void table.value?.reload()
const load = (p: Record<string, unknown>) => modelApi.providers({ ...p, ...(type.value ? { provider_type: type.value } : {}), ...(status.value ? { status: status.value } : {}) })
const moved = computed(() => !!editing.value?.has_credential && data.base_url.trim() !== editing.value.base_url)
const toggle = (p: Provider) => {
  const on = p.status === 'enabled'
  return confirmThen(on ? `停用供应商 ${p.name}？它的模型会立即不能用` : `启用供应商 ${p.name}？`, () => modelApi.updateProvider(p.id, { status: on ? 'disabled' : 'enabled' }), reload)
}
function edit(p: Provider | null) {
  editing.value = p
  Object.assign(data, p ? { name: p.name, provider_type: p.provider_type, base_url: p.base_url, api_key: '' } : { name: '', provider_type: 'anthropic', base_url: URLS.anthropic, api_key: '' })
  visible.value = true
}
function save() {
  const key = data.api_key ? { api_key: data.api_key } : {}
  const body = { name: data.name, base_url: data.base_url, ...key }
  const id = editing.value?.id
  // 改接口地址会影响锁定了旧配置的 Agent 版本：先确认影响再改
  const save = () => id
    ? withImpactConfirm((token, silent) => modelApi.updateProvider(id, { ...body, confirm_token: token }, { silent }))
    : modelApi.createProvider({ ...body, provider_type: data.provider_type })
  return submit(form.value, save, reload)
}
</script>
<template>
  <PageTable ref="table" :load="load" searchable="搜索供应商">
    <template #filters="{ reload: search }">
      <el-select v-model="type" placeholder="全部类型" clearable style="width: 150px" :value-on-clear="''" @change="search"><el-option v-for="(v, k) in PROVIDERS" :key="k" :label="v" :value="k" /></el-select>
      <el-select v-model="status" placeholder="全部状态" clearable style="width: 110px" :value-on-clear="''" @change="search"><el-option label="启用" value="enabled" /><el-option label="停用" value="disabled" /></el-select>
    </template>
    <template #actions><el-button type="primary" icon="Plus" @click="edit(null)">添加供应商</el-button></template>
    <el-table-column label="名称" prop="name" min-width="140" />
    <el-table-column label="类型和协议" width="190"><template #default="{ row }">{{ PROVIDERS[row.provider_type] }}<div class="muted">{{ PROTOCOLS[row.api_protocol] }}</div></template></el-table-column>
    <el-table-column label="接口地址" min-width="220"><template #default="{ row }"><span class="mono">{{ row.base_url }}</span></template></el-table-column>
    <el-table-column label="API Key" width="130"><template #default="{ row }"><span v-if="row.has_credential" class="mono">{{ row.api_key_masked }}</span><span v-else class="muted">未配置</span></template></el-table-column>
    <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
    <el-table-column label="操作" width="230"><template #default="{ row }"><el-button link type="primary" @click="edit(row)">编辑</el-button><el-button link type="primary" @click="toggle(row)">{{ row.status === 'enabled' ? '停用' : '启用' }}</el-button><el-button v-if="row.has_credential" link type="danger" @click="confirmThen(`清除 ${row.name} 的 API Key？清除后不能恢复`, () => modelApi.clearCredential(row.id), reload)">清除密钥</el-button><el-button link type="danger" @click="confirmThen(`删除供应商 ${row.name}？`, () => modelApi.deleteProvider(row.id), reload)">删除</el-button></template></el-table-column>
  </PageTable>
  <el-dialog v-model="visible" :title="editing ? '编辑供应商' : '添加供应商'" width="520px" @closed="data.api_key = ''">
    <el-form ref="form" :model="data" label-position="top" :rules="{ name: required('名称'), base_url: required('接口地址'), api_key: moved ? required('新地址的 API Key') : [] }">
      <el-form-item label="类型"><el-select v-model="data.provider_type" :disabled="!!editing" @change="data.base_url = URLS[data.provider_type] ?? ''"><el-option v-for="(v, k) in PROVIDERS" :key="k" :label="v" :value="k" /></el-select></el-form-item>
      <el-form-item label="名称" prop="name"><el-input v-model="data.name" /></el-form-item>
      <el-form-item label="接口地址" prop="base_url"><el-input v-model="data.base_url" placeholder="主机必须在服务器的出站白名单里" /></el-form-item>
      <el-form-item label="API Key" prop="api_key"><el-input v-model="data.api_key" type="password" autocomplete="new-password" :placeholder="editing?.has_credential ? moved ? '改了接口地址，必须重新填写' : `已保存 ${editing.api_key_masked}，不填则保留` : '加密保存，保存后不能再查看'" /></el-form-item>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
</template>
