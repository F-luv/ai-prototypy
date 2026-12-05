<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { agentApi, systemApi } from '@/api'
import { useAuth } from '@/stores/auth'
import type { Agent, AgentVersion, CopyPlan, ResourceOptions, TeamBrief } from '@/types'
import ModelPicker from './workbench/ModelPicker.vue'

/**
 * 复制成新草稿。先预览：模型对目标团队能不能用（不能用要明确选一个，不会自动换）、哪些工具和 Skill 不能用
 * （勾选后才去掉）、从历史版本复制时和版本锁定的内容有什么不同。共享团队、会话、执行记录、版本、启停都不复制。
 */
const source = defineModel<Agent | null>({ required: true })
const router = useRouter()
const auth = useAuth()
const data = reactive({ name: '', code: '', team_id: '', source: 'draft', model_route_id: '', drop_unusable: false })
const teams = ref<TeamBrief[]>([])
const versions = ref<AgentVersion[]>([])
const plan = ref<CopyPlan | null>(null)
const options = ref<ResourceOptions | null>(null)
const busy = ref(false)
const ownTeams = computed(() => (auth.can('system:admin') ? teams.value : teams.value.filter((t) => auth.me?.teams.some((m) => m.id === t.id))))

watch(source, async (a) => {
  plan.value = null
  if (!a) return
  Object.assign(data, { name: `${a.name}（副本）`, code: `${a.code}-copy`.slice(0, 50), team_id: a.team_id, source: 'draft', model_route_id: '', drop_unusable: false })
  ;[teams.value, versions.value] = await Promise.all([systemApi.teamOptions().catch(() => []), agentApi.versions(a.id).catch(() => [])])
})
// 换了来源或团队，原来的预览就不算数了
watch(() => [data.team_id, data.source], () => { plan.value = null; data.model_route_id = ''; data.drop_unusable = false })
const body = () => ({ ...data, model_route_id: data.model_route_id || null })
const blocked = computed(() => !!plan.value && ((!!plan.value.route_problem && !data.model_route_id)
  || ((plan.value.unusable.tools.length + plan.value.unusable.skills.length > 0) && !data.drop_unusable)))

async function go() {
  const a = source.value
  if (!a || !data.code || !data.name) return
  busy.value = true
  try {
    if (!plan.value) {
      plan.value = await agentApi.copy(a.id, { ...body(), dry_run: true })
      if (plan.value.code_taken) data.code = plan.value.suggested_code
      if (plan.value.route_problem) {
        options.value = await agentApi.resourceOptions({ team_id: data.team_id, runtime_type: a.runtime_type }).catch(() => null)
      }
      // 没有任何要用户决定或知道的事，直接复制
      if (plan.value.route_problem || plan.value.notes.length || plan.value.code_taken
        || plan.value.unusable.tools.length || plan.value.unusable.skills.length) return
    }
    const done = await agentApi.copy(a.id, body())
    source.value = null
    if (done.agent) void router.push(`/agents/${done.agent.id}`)
  } catch { /* 错误已提示 */ } finally {
    busy.value = false
  }
}
</script>
<template>
  <el-dialog :model-value="!!source" :title="`复制 ${source?.name ?? ''}`" width="600px" @close="source = null">
    <el-form label-position="top">
      <div class="two">
        <el-form-item label="新名称"><el-input v-model="data.name" maxlength="100" /></el-form-item>
        <el-form-item label="新编码"><el-input v-model="data.code" /></el-form-item>
        <el-form-item label="归属团队"><el-select v-model="data.team_id"><el-option v-for="t in ownTeams" :key="t.id" :label="t.name" :value="t.id" /></el-select></el-form-item>
        <el-form-item label="从哪里复制">
          <el-select v-model="data.source">
            <el-option label="当前草稿" value="draft" />
            <el-option v-for="v in versions" :key="v.id" :label="`已发布版本 v${v.version_no}`" :value="v.id" />
          </el-select>
        </el-form-item>
      </div>
    </el-form>
    <p class="muted">会复制提示词、模型、工具、Skill、参数、变量和开场白，生成一个新草稿。不复制共享团队、会话、执行记录、版本和启停状态，也不会自动发布。</p>
    <template v-if="plan">
      <el-alert v-if="plan.code_taken" type="warning" :closable="false" :title="`编码已被占用，已换成 ${plan.suggested_code}`" />
      <el-alert v-for="n in plan.notes" :key="n" type="warning" :closable="false" :title="n" />
      <div v-if="plan.route_problem" class="block">
        <el-alert type="error" :closable="false" :title="`${plan.route_problem}。不会自动换成别的模型，请选一个目标团队能用的：`" />
        <ModelPicker v-model="data.model_route_id" :routes="options?.routes ?? []" :needs-tools="false" :can-create-route="false" />
      </div>
      <div v-if="plan.unusable.tools.length || plan.unusable.skills.length" class="block">
        <el-alert type="error" :closable="false" :title="`目标团队不能用：${[...plan.unusable.tools, ...plan.unusable.skills].join('、')}`" />
        <el-checkbox v-model="data.drop_unusable">去掉这些再复制</el-checkbox>
      </div>
    </template>
    <template #footer>
      <el-button @click="source = null">取消</el-button>
      <el-button type="primary" :loading="busy" :disabled="blocked" @click="go">{{ plan ? '确认复制' : '复制' }}</el-button>
    </template>
  </el-dialog>
</template>
<style scoped>
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 0 16px; }
.block { margin-top: 8px; display: flex; flex-direction: column; gap: 6px; }
</style>
