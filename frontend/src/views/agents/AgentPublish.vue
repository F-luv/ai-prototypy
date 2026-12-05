<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { ref, watch } from 'vue'
import { agentApi } from '@/api'
import { ApiError } from '@/api/http'
import type { Agent, AgentCheck, DiffChange } from '@/types'

// 发布前先检查草稿：有错误不能发布，提醒只给人看
const agent = defineModel<Agent | null>({ required: true })
const emit = defineEmits<{ published: [] }>()
const report = ref<AgentCheck['draft'] | null>(null)
const changes = ref<DiffChange[] | null>(null)
const note = ref('')
const busy = ref(false)
// 发布并同时启用：默认不勾。后端仍是两个独立操作，发布不改变启停的规则不变
const alsoEnable = ref(false)
watch(agent, async (a) => {
  report.value = null
  changes.value = null
  note.value = ''
  alsoEnable.value = false
  if (!a) return
  report.value = (await agentApi.check(a.id).catch(() => null))?.draft ?? null
  if (a.current_version_no) changes.value = (await agentApi.diff(a.id, 'current', 'draft').catch(() => null))?.changes ?? null
})
async function publish() {
  const a = agent.value
  if (!a) return
  busy.value = true
  try {
    const v = await agentApi.publish(a.id, note.value, a.revision)
    agent.value = null
    emit('published')
    if (alsoEnable.value && a.status !== 'enabled') {
      try {
        await agentApi.enable(a.id, { silent: true })
        ElMessage.success(`已发布 v${v.version_no} 并启用，用户马上能用`)
      } catch (e) {
        const why = e instanceof ApiError ? e.message : '启用失败'
        await ElMessageBox.alert(`已发布 v${v.version_no}，但启用失败：${why}。Agent 仍是停用状态，处理好后再点“启用”。`, '发布成功，启用失败', { type: 'warning' })
      }
      emit('published')
    } else if (a.status === 'draft') {
      await ElMessageBox.alert(`已发布 v${v.version_no}。新 Agent 第一次发布后是停用的，确认没问题后，点“启用”，用户才能用。`, '发布成功', { type: 'success' })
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
    <p class="muted">发布的是已保存的草稿（rev {{ agent?.revision }}），生成不能修改的新版本。</p>
    <p v-if="agent?.status === 'enabled'" class="muted">这个 Agent 正在启用，新版本发布后马上给用户用，所以也要满足启用条件（比如模型必须有 API Key）。</p>
    <div v-if="!report" class="muted">正在检查……</div>
    <template v-else>
      <el-alert v-for="e in report.errors" :key="e.code + e.message" :title="e.message" type="error" :closable="false" show-icon style="margin-bottom: 6px" />
      <el-alert v-for="w in report.warnings" :key="w.code + w.message" :title="w.message" type="warning" :closable="false" show-icon style="margin-bottom: 6px" />
      <el-alert v-if="report.ok && !report.warnings.length" title="检查通过" type="success" :closable="false" show-icon style="margin-bottom: 6px" />
      <p v-if="changes" class="muted">和线上版本相比改了：{{ changes.map((c) => c.label).join('、') || '没有改动' }}</p>
      <el-input v-if="report.ok" v-model="note" placeholder="版本说明（可不填）" maxlength="2000" style="margin-top: 8px" />
      <el-checkbox v-if="report.ok && agent && agent.status !== 'enabled'" v-model="alsoEnable" style="margin-top: 8px">发布后同时启用（启用前会检查线上版本的模型、密钥、工具和授权）</el-checkbox>
      <p v-else-if="report.ok && agent" class="muted">发布后保持“启用”状态。</p>
    </template>
    <template #footer>
      <el-button @click="agent = null">{{ report?.ok ? '取消' : '关闭' }}</el-button>
      <el-button v-if="report?.ok" type="primary" :loading="busy" @click="publish">{{ alsoEnable ? '发布并启用' : '发布' }}</el-button>
    </template>
  </el-dialog>
</template>
