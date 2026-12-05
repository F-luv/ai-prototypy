<script setup lang="ts">
import type { FormInstance } from 'element-plus'
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { agentApi, systemApi } from '@/api'
import { useAuth } from '@/stores/auth'
import type { ResourceOptions, TeamBrief } from '@/types'
import { codeRule, required, useDialog } from '@/utils/form'
import ModelPicker from './workbench/ModelPicker.vue'

/** 新建 Agent：只填最少的几项（名称、编码、团队、运行时、模型），建好直接进工作台。
 * 模型必须选，只能选归属团队能用的；不会自动授权，也不会自动选没授权的模型。 */
const open = defineModel<boolean>({ required: true })
const router = useRouter()
const auth = useAuth()
const form = ref<FormInstance>()
const { saving, submit } = useDialog()
const data = reactive({ name: '', code: '', team_id: '', runtime_type: 'generic', model_route_id: '' })
const teams = ref<TeamBrief[]>([])
const options = ref<ResourceOptions | null>(null)
const ownTeams = computed(() => (auth.can('system:admin') ? teams.value : teams.value.filter((t) => auth.me?.teams.some((m) => m.id === t.id))))

watch(open, async (v) => {
  if (!v) return
  Object.assign(data, { name: '', code: '', team_id: '', runtime_type: 'generic', model_route_id: '' })
  teams.value = await systemApi.teamOptions().catch(() => [])
  data.team_id = ownTeams.value[0]?.id ?? ''
})
// 换团队或运行时：先清掉原来选的模型（它可能和新运行时不匹配），等新的列表回来再选默认的。
// 列表回来之前不能创建；切换得快时，过时的回应直接丢掉
watch(() => [open.value, data.team_id, data.runtime_type], async () => {
  if (!open.value || !data.team_id) return
  const key = `${data.team_id}|${data.runtime_type}`
  data.model_route_id = ''
  options.value = null
  const o = await agentApi.resourceOptions({ team_id: data.team_id, runtime_type: data.runtime_type }).catch(() => null)
  if (key !== `${data.team_id}|${data.runtime_type}`) return
  options.value = o
  const usable = o?.routes.filter((r) => r.usable) ?? []
  data.model_route_id = (usable.find((r) => r.is_default) ?? usable[0])?.id ?? ''
})
function save() {
  const body = { ...data, system_prompt: '', tool_ids: [], skill_ids: [], grant_team_ids: [] }
  return submit(form.value, () => agentApi.create(body), (a) => {
    open.value = false
    void router.push(`/agents/${a.id}`)
  })
}
</script>
<template>
  <el-dialog v-model="open" title="新建 Agent" width="560px">
    <el-form ref="form" :model="data" label-position="top" :rules="{ name: required('名称'), code: [required('编码'), codeRule], team_id: required('归属团队'), model_route_id: { required: true, message: '请选择模型', trigger: 'change' } }">
      <el-form-item label="名称" prop="name"><el-input v-model="data.name" maxlength="100" /></el-form-item>
      <el-form-item label="编码" prop="code"><el-input v-model="data.code" placeholder="例如 sales-helper" /></el-form-item>
      <el-form-item label="归属团队" prop="team_id"><el-select v-model="data.team_id"><el-option v-for="t in ownTeams" :key="t.id" :label="t.name" :value="t.id" /></el-select></el-form-item>
      <el-form-item label="运行时"><el-radio-group v-model="data.runtime_type"><el-radio value="generic">Generic Runtime（其他模型）</el-radio><el-radio value="claude">Claude Runtime</el-radio></el-radio-group></el-form-item>
      <el-form-item label="模型" prop="model_route_id">
        <ModelPicker v-model="data.model_route_id" :routes="options?.routes ?? []" :needs-tools="false" :can-create-route="false" />
      </el-form-item>
    </el-form>
    <p class="muted">建好后进入 Agent 工作台：写提示词、选工具、调试、发布都在同一个页面。</p>
    <template #footer><el-button @click="open = false">取消</el-button><el-button type="primary" :loading="saving" :disabled="!data.model_route_id" @click="save">创建并进入工作台</el-button></template>
  </el-dialog>
</template>
