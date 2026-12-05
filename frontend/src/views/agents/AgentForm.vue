<script setup lang="ts">
import type { FormInstance } from 'element-plus'
import { computed, reactive, ref, watch } from 'vue'
import { agentApi, modelApi, skillApi, systemApi, toolApi } from '@/api'
import { useAuth } from '@/stores/auth'
import type { Agent, ModelRoute, TeamBrief, ToolOption } from '@/types'
import { codeRule, required, useDialog } from '@/utils/form'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ agent: Agent | null }>()
const emit = defineEmits<{ saved: [] }>()
const auth = useAuth()
const form = ref<FormInstance>()
const { saving, submit } = useDialog()
const blank = () => ({
  code: '', team_id: '', name: '', description: '', runtime_type: 'claude', model_route_id: '', system_prompt: '', max_turns: 10,
  permission_policy: 'tool_default', tool_ids: [] as string[], skill_ids: [] as string[], grant_team_ids: [] as string[],
})
const data = reactive(blank())
const routes = ref<ModelRoute[]>([])
const teams = ref<TeamBrief[]>([])
const tools = ref<ToolOption[]>([])
const skills = ref<{ id: string; name: string }[]>([])
const usableRoutes = computed(() => routes.value.filter((r) => r.runtime_type === data.runtime_type))
const ownTeams = computed(() => (auth.can('system:admin') ? teams.value : teams.value.filter((t) => auth.me?.teams.some((m) => m.id === t.id))))

async function loadTeamOptions() {
  tools.value = data.team_id ? await toolApi.options(data.team_id).catch(() => []) : []
  skills.value = data.team_id ? await skillApi.options(data.team_id).catch(() => []) : []
  // 失去授权的工具不再保留，否则保存会被拒绝
  data.tool_ids = data.tool_ids.filter((i) => tools.value.some((t) => t.id === i))
  data.skill_ids = data.skill_ids.filter((i) => skills.value.some((s) => s.id === i))
}
watch(open, async (v) => {
  if (!v) return
  Object.assign(data, blank())
  if (props.agent) {
    const a = props.agent
    Object.assign(data, { ...blank(), ...Object.fromEntries(Object.keys(blank()).map((k) => [k, (a as unknown as Record<string, unknown>)[k]])) })
  }
  ;[routes.value, teams.value] = await Promise.all([modelApi.routes().catch(() => []), systemApi.teamOptions().catch(() => [])])
  if (!data.team_id) data.team_id = ownTeams.value[0]?.id ?? ''
  if (!data.model_route_id) pickRoute()
  await loadTeamOptions()
})
function pickRoute() {
  if (usableRoutes.value.some((r) => r.id === data.model_route_id)) return
  data.model_route_id = (usableRoutes.value.find((r) => r.is_default) ?? usableRoutes.value[0])?.id ?? ''
}
function save() {
  const { code, team_id, ...config } = data
  // 带上打开编辑时看到的 revision：别人这期间改过或发布过，服务器会拒绝，不会悄悄覆盖
  const save = () => props.agent
    ? agentApi.update(props.agent.id, { ...config, expected_revision: props.agent.revision })
    : agentApi.create({ code, team_id, ...config })
  return submit(form.value, save, () => { open.value = false; emit('saved') })
}
</script>
<template>
  <el-drawer v-model="open" :title="agent ? `编辑 ${agent.name}` : '新建 Agent'" size="640px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ name: required('名称'), code: agent ? [] : [required('编码'), codeRule], team_id: required('归属团队'), model_route_id: { required: true, message: '请选择模型', trigger: 'change' } }">
      <div class="two">
        <el-form-item label="名称" prop="name"><el-input v-model="data.name" maxlength="100" /></el-form-item>
        <el-form-item label="编码" prop="code"><el-input v-model="data.code" :disabled="!!agent" placeholder="例如 sales-helper" /></el-form-item>
        <el-form-item label="归属团队" prop="team_id"><el-select v-model="data.team_id" :disabled="!!agent" @change="loadTeamOptions"><el-option v-for="t in ownTeams" :key="t.id" :label="t.name" :value="t.id" /></el-select></el-form-item>
        <el-form-item label="也授权给这些团队"><el-select v-model="data.grant_team_ids" multiple collapse-tags placeholder="只给归属团队"><el-option v-for="t in teams.filter((x) => x.id !== data.team_id)" :key="t.id" :label="t.name" :value="t.id" /></el-select></el-form-item>
      </div>
      <el-form-item label="描述"><el-input v-model="data.description" maxlength="2000" /></el-form-item>
      <div class="two">
        <el-form-item label="运行时"><el-select v-model="data.runtime_type" @change="pickRoute"><el-option label="Claude Runtime" value="claude" /><el-option label="Generic Runtime（其他模型）" value="generic" /></el-select></el-form-item>
        <el-form-item label="模型" prop="model_route_id"><el-select v-model="data.model_route_id" no-data-text="没有匹配这个运行时的模型"><el-option v-for="r in usableRoutes" :key="r.id" :label="`${r.name}（${r.deployment_name}）`" :value="r.id" /></el-select></el-form-item>
      </div>
      <el-form-item label="System Prompt"><el-input v-model="data.system_prompt" type="textarea" :autosize="{ minRows: 6, maxRows: 16 }" maxlength="50000" /></el-form-item>
      <el-form-item label="工具（只列出已启用并授权给归属团队的）"><el-select v-model="data.tool_ids" multiple filterable placeholder="不使用工具" no-data-text="没有可用的工具"><el-option v-for="t in tools" :key="t.id" :label="`${t.server_name} / ${t.tool_name}`" :value="t.id"><span>{{ t.server_name }} / {{ t.tool_name }}</span> <span class="muted">{{ t.permission_policy === 'confirm' ? '（需确认）' : '' }}</span></el-option></el-select></el-form-item>
      <el-form-item label="Skills"><el-select v-model="data.skill_ids" multiple filterable placeholder="不使用" no-data-text="没有可用的 Skill"><el-option v-for="s in skills" :key="s.id" :label="s.name" :value="s.id" /></el-select></el-form-item>
      <div class="two">
        <el-form-item label="工具权限"><el-select v-model="data.permission_policy"><el-option label="按工具自己的设置" value="tool_default" /><el-option label="每次都要用户确认" value="confirm_all" /><el-option label="禁用全部工具" value="no_tools" /></el-select></el-form-item>
        <el-form-item label="最大轮数"><el-input-number v-model="data.max_turns" :min="1" :max="50" /></el-form-item>
      </div>
    </el-form>
    <template #footer><el-button @click="open = false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存草稿</el-button></template>
  </el-drawer>
</template>
<style scoped>
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 0 16px; }
</style>
