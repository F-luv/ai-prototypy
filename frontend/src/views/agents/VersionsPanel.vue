<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { ref, watch } from 'vue'
import { agentApi } from '@/api'
import type { Agent, AgentDiff, AgentVersion, ModelParams, PinnedModel, RestorePlan } from '@/types'
import { formatTime } from '@/utils/format'

/** 版本记录：详情、比较、恢复为草稿。列表的版本抽屉和 Agent 工作台共用。 */
const props = defineProps<{
  agent: Agent
  /** 恢复会覆盖草稿。工作台有未保存的修改时，先问用户；返回 false 就不恢复 */
  beforeRestore?: () => Promise<boolean>
}>()
const emit = defineEmits<{ changed: [] }>()
const items = ref<AgentVersion[]>([])
const diff = ref<AgentDiff | null>(null)
const plan = ref<(RestorePlan & { vid: string }) | null>(null)
const busy = ref(false)
async function load() { items.value = await agentApi.versions(props.agent.id).catch(() => []) }
watch(() => [props.agent.id, props.agent.current_version_no], load, { immediate: true })
defineExpose({ load })

const SOURCE: Record<string, string> = { publish: '发布时锁定', migration: '升级时记录（不是当初发布时的配置）', test: '调试时锁定' }
const STATUS: Record<string, [string, 'success' | 'warning' | 'danger' | 'info']> = {
  ok: ['原样恢复', 'success'], changed: ['内容变了', 'warning'], unusable: ['发布时会被拦下', 'danger'], warn: ['需要注意', 'warning'],
  missing: ['已删除，恢复不了', 'danger'], kept: ['保持草稿现在的设置', 'info'],
}
const modelText = (m: PinnedModel | null) => (!m || m.state !== 'pinned' ? '查不到锁定的模型，不能执行' : `${m.deployment_name}（${m.model_name}）`)
const paramText = (p?: ModelParams) => [p?.temperature != null && `Temperature ${p.temperature}`, p?.max_output_tokens != null && `最大输出 ${p.max_output_tokens}`].filter(Boolean).join('、') || '沿用模型的设置'
const show = (v: unknown) => (Array.isArray(v) ? v.join('、') || '无' : String(v ?? '无'))

async function compare(base: string, target: string) {
  diff.value = await agentApi.diff(props.agent.id, base, target).catch(() => null)
}
async function preview(v: AgentVersion) {
  if (props.beforeRestore && !(await props.beforeRestore())) return
  const p = await agentApi.restorePreview(props.agent.id, v.id).catch(() => null)
  if (p) plan.value = { ...p, vid: v.id }
}
async function restore() {
  const p = plan.value
  if (!p) return
  busy.value = true
  try {
    await agentApi.restore(props.agent.id, p.vid, p.revision, p.digest)
    plan.value = null
    ElMessage.success(`已把 v${p.version_no} 的内容恢复成草稿。线上版本没变，检查无误后再发布`)
    emit('changed')
  } catch { /* 错误已提示 */ } finally {
    busy.value = false
  }
}
</script>
<template>
  <div>
    <p class="muted">已发布的版本不能修改，历史执行始终对应当时的版本和锁定的模型。</p>
    <el-button v-if="agent.current_version_no" size="small" @click="compare('current', 'draft')">草稿和线上版本比较</el-button>
    <p v-if="!items.length" class="muted">还没有发布过版本。</p>
    <el-collapse style="margin-top: 8px">
      <el-collapse-item v-for="v in items" :key="v.id" :name="v.id">
        <template #title>
          <b>v{{ v.version_no }}</b>&nbsp;<span class="muted">{{ formatTime(v.created_at) }} · {{ v.release_note }}</span>
          <el-tag v-if="v.model?.changed" type="danger" size="small" style="margin-left: 6px">模型已改</el-tag>
        </template>
        <p>模型：{{ modelText(v.model) }} <span class="muted">· {{ SOURCE[v.model?.source ?? ''] ?? '' }}</span></p>
        <p v-if="v.model?.base_url" class="muted mono">{{ v.model.base_url }}</p>
        <p>最大轮数 {{ v.max_turns }} · 工具：{{ v.tools.map((t) => t.tool_name).join('、') || '无' }} · Skills：{{ v.skills.map((s) => `${s.name} v${s.version_no}`).join('、') || '无' }}</p>
        <p>模型参数：{{ paramText(v.model_params) }}<template v-if="v.variables?.length"> · 输入变量：{{ v.variables.map((x) => x.label || x.name).join('、') }}</template></p>
        <pre class="json">{{ v.system_prompt || '（空）' }}</pre>
        <p v-if="v.opening" class="muted">开场白：{{ v.opening }}</p>
        <el-button size="small" @click="compare(v.id, 'draft')">和草稿比较</el-button>
        <el-button v-if="agent.status !== 'archived'" size="small" @click="preview(v)">恢复为草稿</el-button>
      </el-collapse-item>
    </el-collapse>

    <el-dialog :model-value="!!diff" :title="`比较：${diff?.base} → ${diff?.target}`" width="720px" append-to-body @close="diff = null">
      <p v-if="diff && !diff.changes.length" class="muted">没有不同。</p>
      <div v-for="c in diff?.changes ?? []" :key="c.field" style="margin-bottom: 12px">
        <b>{{ c.label }}</b> <span v-if="c.note" class="muted">{{ c.note }}</span>
        <div v-if="c.field === 'system_prompt' || c.field === 'opening'" style="display: flex; gap: 8px">
          <pre class="json" style="flex: 1">{{ c.before || '（空）' }}</pre>
          <pre class="json" style="flex: 1">{{ c.after || '（空）' }}</pre>
        </div>
        <p v-else>{{ show(c.before) }} → {{ show(c.after) }}</p>
      </div>
    </el-dialog>

    <el-dialog :model-value="!!plan" :title="`把 v${plan?.version_no} 恢复为草稿`" width="640px" append-to-body @close="plan = null">
      <el-alert v-if="plan?.blocked" :title="plan.blocked" type="error" :closable="false" show-icon />
      <p v-else class="muted">会覆盖现在的草稿。线上版本、启停状态都不变；恢复后要重新通过检查，发布出来是新的版本号。</p>
      <el-table :data="plan?.items ?? []" size="small">
        <el-table-column label="项目" width="160"><template #default="{ row }">{{ row.name }}</template></el-table-column>
        <el-table-column label="情况" width="150"><template #default="{ row }"><el-tag :type="STATUS[row.status][1]" size="small">{{ STATUS[row.status][0] }}</el-tag></template></el-table-column>
        <el-table-column label="说明" prop="detail" />
      </el-table>
      <template #footer>
        <el-button @click="plan = null">取消</el-button>
        <el-button type="primary" :loading="busy" :disabled="!!plan?.blocked" @click="restore">确认恢复</el-button>
      </template>
    </el-dialog>
  </div>
</template>
