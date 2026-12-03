<script setup lang="ts">
import { ElMessage, type FormInstance } from 'element-plus'
import { reactive, ref } from 'vue'
import { toolApi } from '@/api'
import PageTable from '@/components/PageTable.vue'
import StatusTag from '@/components/StatusTag.vue'
import type { McpServer } from '@/types'
import { codeRule, confirmThen, required, useDialog } from '@/utils/form'
import { formatTime } from '@/utils/format'

const table = ref<{ reload: () => Promise<void> }>()
const form = ref<FormInstance>()
const editing = ref<McpServer | null>(null)
const launchers = ref<{ key: string; description: string }[]>([])
const busy = ref('')
const { visible, saving, submit } = useDialog()
const blank = () => ({ code: '', name: '', description: '', transport: 'streamable_http', url: '', launcher_key: '', auth_type: 'none', auth_header: '', auth_secret: '', status: 'enabled' })
const data = reactive(blank())
const reload = () => void table.value?.reload()
async function edit(s: McpServer | null) {
  editing.value = s
  Object.assign(data, blank(), s ? { ...s, url: s.url ?? '', launcher_key: s.launcher_key ?? '', auth_header: s.auth_header ?? '', auth_secret: '' } : {})
  launchers.value = await toolApi.launchers().catch(() => [])
  visible.value = true
}
function save() {
  const http = data.transport === 'streamable_http'
  const body: Record<string, unknown> = { name: data.name, description: data.description, ...(http ? { url: data.url, auth_type: data.auth_type } : { launcher_key: data.launcher_key }) }
  if (http && data.auth_type === 'header') body.auth_header = data.auth_header
  if (http && data.auth_type !== 'none' && data.auth_secret) body.auth_secret = data.auth_secret
  return submit(form.value, () => (editing.value ? toolApi.updateServer(editing.value.id, { ...body, status: data.status }) : toolApi.createServer({ ...body, code: data.code, transport: data.transport })), reload)
}
async function act(s: McpServer, kind: 'test' | 'sync') {
  busy.value = s.id + kind
  try {
    if (kind === 'test') {
      const r = await toolApi.testServer(s.id)
      if (r.ok) ElMessage.success(`连接成功，发现 ${r.tool_count} 个工具`)
      else ElMessage.error(r.message)
    } else {
      const r = await toolApi.syncServer(s.id)
      ElMessage.success(`新增 ${r.added}，变更 ${r.updated}，失效 ${r.missing}。新增和变更的工具要在“工具”页启用`)
    }
  } catch { /* 已提示 */ } finally {
    busy.value = ''
    reload()
  }
}
</script>
<template>
  <PageTable ref="table" :load="toolApi.servers" searchable="搜索服务">
    <template #actions><el-button type="primary" icon="Plus" @click="edit(null)">新增 MCP 服务</el-button></template>
    <el-table-column label="名称" min-width="140"><template #default="{ row }"><b>{{ row.name }}</b><div class="muted mono">{{ row.code }}</div></template></el-table-column>
    <el-table-column label="连接" min-width="220"><template #default="{ row }"><el-tag size="small" type="info">{{ row.transport === 'stdio' ? 'STDIO' : 'HTTP' }}</el-tag> <span class="mono">{{ row.url ?? `启动项 ${row.launcher_key}` }}</span></template></el-table-column>
    <el-table-column label="认证" width="110"><template #default="{ row }"><span class="mono">{{ row.auth_masked ?? '无' }}</span></template></el-table-column>
    <el-table-column label="工具数" prop="tool_count" width="80" />
    <el-table-column label="健康" width="110"><template #default="{ row }"><el-tooltip :content="row.health_message ?? `检测于 ${formatTime(row.last_checked_at)}`"><span><StatusTag :status="row.health" /></span></el-tooltip></template></el-table-column>
    <el-table-column label="状态" width="80"><template #default="{ row }"><StatusTag :status="row.status" /></template></el-table-column>
    <el-table-column label="操作" width="240" fixed="right">
      <template #default="{ row }">
        <el-button link type="primary" :loading="busy === row.id + 'test'" @click="act(row, 'test')">测试</el-button>
        <el-button link type="primary" :loading="busy === row.id + 'sync'" @click="act(row, 'sync')">获取工具</el-button>
        <el-button link type="primary" @click="edit(row)">编辑</el-button>
        <el-button link type="danger" @click="confirmThen(`删除 ${row.name} 和它的工具？`, () => toolApi.deleteServer(row.id), reload)">删除</el-button>
      </template>
    </el-table-column>
  </PageTable>
  <el-dialog v-model="visible" :title="editing ? '编辑 MCP 服务' : '新增 MCP 服务'" width="520px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ code: editing ? [] : [required('编码'), codeRule], name: required('名称') }">
      <el-form-item label="编码" prop="code"><el-input v-model="data.code" :disabled="!!editing" /></el-form-item>
      <el-form-item label="名称" prop="name"><el-input v-model="data.name" /></el-form-item>
      <el-form-item label="连接方式"><el-radio-group v-model="data.transport" :disabled="!!editing"><el-radio value="streamable_http">Streamable HTTP</el-radio><el-radio value="stdio">STDIO</el-radio></el-radio-group></el-form-item>
      <template v-if="data.transport === 'streamable_http'">
        <el-form-item label="地址"><el-input v-model="data.url" placeholder="主机必须在服务器的出站白名单里" /></el-form-item>
        <el-form-item label="认证"><el-select v-model="data.auth_type"><el-option label="无" value="none" /><el-option label="Bearer Token" value="bearer" /><el-option label="自定义请求头" value="header" /></el-select></el-form-item>
        <el-form-item v-if="data.auth_type === 'header'" label="请求头名称"><el-input v-model="data.auth_header" placeholder="X-Api-Key" /></el-form-item>
        <el-form-item v-if="data.auth_type !== 'none'" label="密钥"><el-input v-model="data.auth_secret" type="password" autocomplete="new-password" :placeholder="editing?.auth_masked ? `已保存 ${editing.auth_masked}，不填则保留` : '加密保存'" /></el-form-item>
      </template>
      <el-form-item v-else label="启动项"><el-select v-model="data.launcher_key" no-data-text="运维还没有登记启动项"><el-option v-for="l in launchers" :key="l.key" :label="`${l.key} ${l.description}`" :value="l.key" /></el-select><span class="muted">启动命令由运维写在服务器配置文件里，网页上不能填写</span></el-form-item>
      <el-form-item label="说明"><el-input v-model="data.description" /></el-form-item>
      <el-form-item v-if="editing" label="状态"><el-switch v-model="data.status" active-value="enabled" inactive-value="disabled" active-text="启用" /></el-form-item>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存</el-button></template>
  </el-dialog>
</template>
