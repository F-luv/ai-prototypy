<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { ref, watch } from 'vue'
import { agentApi } from '@/api'
import type { Agent, AgentCheck } from '@/types'

// 发布前先检查草稿：有错误不能发布，提醒只给人看
const agent = defineModel<Agent | null>({ required: true })
const emit = defineEmits<{ published: [] }>()
const report = ref<AgentCheck['draft'] | null>(null)
const note = ref('')
const busy = ref(false)
watch(agent, async (a) => {
  report.value = null
  note.value = ''
  if (a) report.value = (await agentApi.check(a.id).catch(() => null))?.draft ?? null
})
async function publish() {
  const a = agent.value
  if (!a) return
  busy.value = true
  try {
    const v = await agentApi.publish(a.id, note.value, a.revision)
    agent.value = null
    emit('published')
    if (a.status === 'draft') {
      await ElMessageBox.alert(`已发布 v${v.version_no}。新 Agent 第一次发布后是停用的，确认没问题后，在列表里点“启用”，用户才能用。`, '发布成功', { type: 'success' })
    } else {
      ElMessage.success(`已发布 v${v.version_no}，${a.status === 'enabled' ? '用户马上用上' : 'Agent 仍是停用状态'}`)
    }
  } catch { /* 错误已提示 */ } finally {
    busy.value = false
  }
}
</script>
<template>
  <el-dialog :model-value="!!agent" :title="`发布 ${agent?.name ?? ''}`" width="560px" @close="agent = null">
    <p class="muted">发布后生成不能修改的新版本。发布不会改变启用或停用状态。</p>
    <p v-if="agent?.status === 'enabled'" class="muted">这个 Agent 正在启用，新版本发布后马上给用户用，所以也要满足启用条件（比如模型必须有 API Key）。</p>
    <div v-if="!report" class="muted">正在检查……</div>
    <template v-else>
      <el-alert v-for="e in report.errors" :key="e.code + e.message" :title="e.message" type="error" :closable="false" show-icon style="margin-bottom: 6px" />
      <el-alert v-for="w in report.warnings" :key="w.code + w.message" :title="w.message" type="warning" :closable="false" show-icon style="margin-bottom: 6px" />
      <el-alert v-if="report.ok && !report.warnings.length" title="检查通过" type="success" :closable="false" show-icon style="margin-bottom: 6px" />
      <el-input v-if="report.ok" v-model="note" placeholder="版本说明（可不填）" maxlength="2000" style="margin-top: 8px" />
    </template>
    <template #footer>
      <el-button @click="agent = null">{{ report?.ok ? '取消' : '关闭' }}</el-button>
      <el-button v-if="report?.ok" type="primary" :loading="busy" @click="publish">发布</el-button>
    </template>
  </el-dialog>
</template>
