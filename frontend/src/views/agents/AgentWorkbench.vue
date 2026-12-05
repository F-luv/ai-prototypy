<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { agentApi, modelApi, systemApi } from '@/api'
import { ApiError, showError } from '@/api/http'
import StatusTag from '@/components/StatusTag.vue'
import { useAuth } from '@/stores/auth'
import type { Agent, AgentConfig, Deployment, ModelRoute, ResourceOptions, TeamBrief } from '@/types'
import { confirmThen } from '@/utils/form'
import AgentCopy from './AgentCopy.vue'
import AgentPublish from './AgentPublish.vue'
import VersionsPanel from './VersionsPanel.vue'
import CheckPanel from './workbench/CheckPanel.vue'
import DebugPanel from './workbench/DebugPanel.vue'
import ModelPicker from './workbench/ModelPicker.vue'
import ParamsEditor from './workbench/ParamsEditor.vue'
import ResourcePicker, { type Choice } from './workbench/ResourcePicker.vue'
import VariablesEditor from './workbench/VariablesEditor.vue'

/**
 * Agent 工作台：左边配置，右边调试、检查结果和版本，顶部统一操作。已有模型、工具、Skill 时，不用离开这个页面
 * 就能配置、调试、发布和启用。三种状态分开显示：未保存（页面上的修改）、未发布（已保存的草稿和线上版本不同）、
 * 模型已改（线上版本锁定的模型配置变了）。保存、发布、恢复都带 revision；冲突时保留输入，不覆盖别人的修改。
 */
const route = useRoute()
const router = useRouter()
const auth = useAuth()
const agent = ref<Agent | null>(null) // 服务器上的草稿：最后一次读到或保存成功的
const form = ref<AgentConfig | null>(null) // 页面上正在编辑的
const options = ref<ResourceOptions | null>(null)
const teams = ref<TeamBrief[]>([])
const tab = ref(['check', 'versions'].includes(String(route.query.tab)) ? String(route.query.tab) : 'debug')
const sections = ref(['model', 'prompt', 'tools']) // 常用的默认展开，高级的折叠
const saving = ref(false)
const LABELS = {
  name: '名称', description: '描述', runtime_type: '运行时', model_route_id: '模型', system_prompt: '系统提示词',
  max_turns: '最大轮数', permission_policy: '工具权限', tool_ids: '工具', skill_ids: 'Skills', grant_team_ids: '共享团队',
  model_params: '模型参数', variables: '输入变量', opening: '开场白',
} as const
type Field = keyof typeof LABELS
const FIELDS = Object.keys(LABELS) as Field[]
const conflict = ref<{ latest: Agent; mine: Field[]; both: Field[] } | null>(null)
const marked = ref<Field[]>([]) // 你和别人都改过的字段
const publishing = ref<Agent | null>(null)
const copying = ref<Agent | null>(null)
const newRoute = reactive({ open: false, name: '', code: '', deployment_id: '' })
const deployments = ref<Deployment[]>([])



function toForm(a: Agent): AgentConfig {
  return JSON.parse(JSON.stringify({
    name: a.name, description: a.description, runtime_type: a.runtime_type, model_route_id: a.model_route_id ?? '',
    system_prompt: a.system_prompt, max_turns: a.max_turns, permission_policy: a.permission_policy,
    tool_ids: [...a.tool_ids].sort(), skill_ids: [...a.skill_ids].sort(), grant_team_ids: [...a.grant_team_ids].sort(),
    model_params: a.model_params ?? {}, variables: a.variables ?? [], opening: a.opening ?? '',
  }))
}
/** 比较用的样子：id 列表不看顺序，参数不看键的顺序 */
function norm(f: AgentConfig, k: Field): string {
  const v = f[k]
  if (k === 'model_params') return JSON.stringify(Object.entries(v as object).filter(([, x]) => x != null).sort())
  if (Array.isArray(v) && typeof v[0] !== 'object') return JSON.stringify([...(v as string[])].sort())
  return JSON.stringify(v)
}
const changed = (a: AgentConfig, b: AgentConfig) => FIELDS.filter((k) => norm(a, k) !== norm(b, k))
const dirtyFields = computed(() => (agent.value && form.value ? changed(form.value, toForm(agent.value)) : []))
const dirty = computed(() => dirtyFields.value.length > 0)
const mark = (k: Field) => (marked.value.includes(k) ? 'conflict' : '')

const chosenRoute = computed(() => options.value?.routes.find((r) => r.id === form.value?.model_route_id) ?? null)
const toolChoices = computed<Choice[]>(() => (options.value?.tools ?? []).map((t) => ({
  id: t.id, label: t.server_name ? `${t.server_name} / ${t.tool_name}` : t.tool_name, description: t.description,
  usable: t.usable, reason: t.reason, bound: t.bound, tag: t.permission_policy === 'confirm' ? '需确认' : undefined,
})))
const skillChoices = computed<Choice[]>(() => (options.value?.skills ?? []).map((s) => ({
  id: s.id, label: s.name, description: s.description, usable: s.usable, reason: s.reason, bound: s.bound,
})))
// 开发者只能共享给自己所在的团队（已经共享的保留）；管理员可以共享给任意团队
const shareable = computed(() => teams.value.filter((t) => t.id !== agent.value?.team_id
  && (auth.can('system:admin') || auth.me?.teams.some((m) => m.id === t.id) || agent.value?.grant_team_ids.includes(t.id))))

async function load() {
  const id = String(route.params.id)
  try {
    agent.value = await agentApi.detail(id, { silent: true })
  } catch {
    ElMessage.error('Agent 不存在，或者你没有管理它的权限')
    void router.replace('/agents')
    return
  }
  form.value = toForm(agent.value)
  conflict.value = null
  marked.value = []
  teams.value = await systemApi.teamOptions().catch(() => [])
  await loadOptions()
}
async function loadOptions() {
  if (!agent.value || !form.value) return
  options.value = await agentApi.resourceOptions({
    agent_id: agent.value.id, runtime_type: form.value.runtime_type, share_team_ids: form.value.grant_team_ids,
  }).catch(() => null)
}
watch(() => route.params.id, (id) => { if (id) void load() }, { immediate: true })
watch(() => (form.value ? `${form.value.runtime_type}|${[...form.value.grant_team_ids].sort().join()}` : ''), (_, old) => {
  if (old) void loadOptions()
})

/** 保存草稿，返回新的 revision；失败返回 null（错误已提示，输入保留在页面上） */
async function save(): Promise<number | null> {
  const a = agent.value
  const f = form.value
  if (!a || !f) return null
  if (conflict.value) {
    ElMessage.warning('草稿被别人改过，先在上面选择怎么处理')
    return null
  }
  saving.value = true
  try {
    const saved = await agentApi.update(a.id, { ...f, expected_revision: a.revision }, { silent: true })
    agent.value = saved
    form.value = toForm(saved)
    marked.value = []
    ElMessage.success(`已保存草稿 rev ${saved.revision}`)
    return saved.revision
  } catch (e) {
    if (e instanceof ApiError && e.code === 'AGENT_EDIT_CONFLICT') await onConflict()
    else if (e instanceof ApiError) showError(e)
    return null
  } finally {
    saving.value = false
  }
}
async function onConflict() {
  const a = agent.value
  const f = form.value
  if (!a || !f) return
  const latest = await agentApi.detail(a.id)
  const base = toForm(a)
  const theirs = toForm(latest)
  const mine = changed(f, base)
  const other = changed(theirs, base)
  conflict.value = { latest, mine, both: mine.filter((k) => other.includes(k) && norm(f, k) !== norm(theirs, k)) }
}
/** 以别人最新的草稿为底，把我改过的字段放回去。两边都改过的标出来，由用户确认后再保存 */
function keepMine() {
  const c = conflict.value
  if (!c || !form.value) return
  const merged = toForm(c.latest) as unknown as Record<Field, unknown>
  for (const k of c.mine) merged[k] = JSON.parse(JSON.stringify(form.value[k as keyof AgentConfig]))
  agent.value = c.latest
  form.value = merged as unknown as AgentConfig
  marked.value = c.both
  conflict.value = null
  ElMessage.info('已载入最新的草稿，并保留了你改的内容。红框标出的是你和别人都改过的地方，确认后再保存')
}
function dropMine() {
  const c = conflict.value
  if (!c) return
  agent.value = c.latest
  form.value = toForm(c.latest)
  marked.value = []
  conflict.value = null
}
async function refresh() {
  if (!agent.value) return
  const a = await agentApi.detail(agent.value.id)
  agent.value = a
  form.value = toForm(a)
  await loadOptions()
}
async function openPublish() {
  if (dirty.value && (await save()) === null) return
  publishing.value = agent.value
}
function toggle() {
  const a = agent.value
  if (!a) return
  const on = a.status === 'enabled'
  void confirmThen(on ? `停用 ${a.name}？用户将不能再使用。` : `启用 ${a.name}？启用前会检查线上版本的模型、密钥、工具和授权。`,
    () => (on ? agentApi.disable(a.id) : agentApi.enable(a.id)), () => void refresh(), on ? '已停用' : '已启用')
}
function archive() {
  const a = agent.value
  if (!a) return
  void confirmThen(`归档 ${a.name}？归档后用户不能再用，也不能编辑和发布。历史会话、执行记录和版本都会保留，以后可以取消归档。`,
    () => agentApi.archive(a.id), () => void refresh(), '已归档')
}
async function beforeRestore(): Promise<boolean> {
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm('有未保存的修改。恢复会用旧版本覆盖草稿，这些修改会丢掉。', '先处理未保存的修改', {
      confirmButtonText: '放弃修改，继续恢复', cancelButtonText: '取消', type: 'warning',
    })
    if (agent.value) form.value = toForm(agent.value)
    return true
  } catch {
    return false
  }
}
function insertVariable(name: string) {
  if (form.value) form.value.system_prompt += `{{${name}}}`
}
async function openNewRoute() {
  deployments.value = (await modelApi.deployments({ size: 100 })).items
  Object.assign(newRoute, { open: true, name: '', code: '', deployment_id: '' })
}
async function createRoute() {
  try {
    const r = (await modelApi.createRoute({ code: newRoute.code, name: newRoute.name, deployment_id: newRoute.deployment_id, is_default: false })) as ModelRoute
    newRoute.open = false
    await loadOptions()
    if (form.value) form.value.model_route_id = r.id
  } catch { /* 错误已提示 */ }
}
const leave = async () => {
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm('有未保存的修改，离开后会丢掉。', '离开工作台', { confirmButtonText: '离开', cancelButtonText: '留下', type: 'warning' })
    return true
  } catch {
    return false
  }
}
onBeforeRouteLeave(leave)
onBeforeRouteUpdate(leave)
</script>
<template>
  <div v-if="agent && form" class="wb">
    <header class="top">
      <el-button link icon="ArrowLeft" @click="router.push('/agents')">Agent 管理</el-button>
      <h1>{{ agent.name }}</h1>
      <span class="muted mono">{{ agent.code }}</span>
      <el-tag size="small" type="info">{{ agent.team_name }}</el-tag>
      <StatusTag :status="agent.status" />
      <span class="muted">{{ agent.current_version_no ? `线上 v${agent.current_version_no}` : '未发布' }} · 草稿 rev {{ agent.revision }}</span>
      <el-tag v-if="dirty" type="warning" size="small" class="state">未保存：{{ dirtyFields.map((k) => LABELS[k]).join('、') }}</el-tag>
      <el-tag v-else-if="agent.current_version_no && agent.has_unpublished_changes" type="warning" effect="plain" size="small" class="state">有未发布的修改</el-tag>
      <el-tag v-if="agent.model_changed" type="danger" size="small" class="state">线上版本的模型已改，要重新发布</el-tag>
      <span class="grow" />
      <el-button :disabled="!dirty || !!conflict || agent.status === 'archived'" :loading="saving" @click="save">保存草稿</el-button>
      <el-button type="primary" :disabled="agent.status === 'archived' || !!conflict" @click="openPublish">{{ dirty ? '保存并发布…' : '发布…' }}</el-button>
      <el-button v-if="agent.status === 'enabled' || agent.status === 'disabled'" @click="toggle">{{ agent.status === 'enabled' ? '停用' : '启用' }}</el-button>
      <el-dropdown trigger="click">
        <el-button icon="More">更多</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item @click="copying = agent">复制成新 Agent</el-dropdown-item>
            <el-dropdown-item v-if="agent.current_version_no && agent.status !== 'archived'" @click="archive">归档</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </header>
    <el-alert v-if="conflict" type="error" :closable="false" show-icon :title="`草稿已经被别人改过（现在是 rev ${conflict.latest.revision}）。你的修改还在页面上，没有覆盖别人的内容。`">
      <p v-if="conflict.both.length">你和别人都改了：{{ conflict.both.map((k) => LABELS[k]).join('、') }}</p>
      <el-button size="small" type="primary" @click="keepMine">载入最新并保留我的修改</el-button>
      <el-button size="small" @click="dropMine">放弃我的修改</el-button>
    </el-alert>
    <el-alert v-if="agent.status === 'archived'" type="info" :closable="false" title="Agent 已归档，只能查看。要修改请先在 Agent 管理里取消归档" />
    <div class="body">
      <section class="left">
        <el-form label-position="top" :disabled="agent.status === 'archived'">
          <div class="two">
            <el-form-item label="名称" :class="mark('name')"><el-input v-model="form.name" maxlength="100" /></el-form-item>
            <el-form-item label="描述" :class="mark('description')"><el-input v-model="form.description" maxlength="2000" /></el-form-item>
          </div>
          <el-collapse v-model="sections">
            <el-collapse-item name="model" title="模型">
              <div :class="mark('model_route_id')">
                <ModelPicker v-model="form.model_route_id" :routes="options?.routes ?? []" :needs-tools="form.tool_ids.length > 0 && form.permission_policy !== 'no_tools'"
                  :can-create-route="!!options?.can_create_route" @create-route="openNewRoute" />
              </div>
            </el-collapse-item>
            <el-collapse-item name="prompt" title="系统提示词">
              <el-input v-model="form.system_prompt" :class="mark('system_prompt')" type="textarea" :autosize="{ minRows: 8, maxRows: 24 }" maxlength="50000" show-word-limit aria-label="系统提示词" />
            </el-collapse-item>
            <el-collapse-item name="tools" :title="`工具（已选 ${form.tool_ids.length}）`">
              <div :class="mark('tool_ids')"><ResourcePicker v-model="form.tool_ids" :items="toolChoices" empty="没有授权给你所在团队的工具" /></div>
            </el-collapse-item>
            <el-collapse-item name="params" title="模型参数（高级）">
              <div :class="mark('model_params')"><ParamsEditor v-model="form.model_params" :support="chosenRoute?.params ?? null" /></div>
            </el-collapse-item>
            <el-collapse-item name="skills" :title="`Skills（高级，已选 ${form.skill_ids.length}）`">
              <div :class="mark('skill_ids')"><ResourcePicker v-model="form.skill_ids" :items="skillChoices" empty="没有授权给你所在团队的 Skill" /></div>
            </el-collapse-item>
            <el-collapse-item name="variables" title="输入变量和开场白（高级）">
              <div :class="mark('variables')"><VariablesEditor v-model="form.variables" @insert="insertVariable" /></div>
              <el-form-item label="开场白（只在对话开始时显示给用户，不发给模型）" :class="mark('opening')">
                <el-input v-model="form.opening" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" maxlength="2000" show-word-limit />
              </el-form-item>
            </el-collapse-item>
            <el-collapse-item name="runtime" title="运行设置和共享（高级）">
              <div class="two">
                <el-form-item label="运行时" :class="mark('runtime_type')">
                  <el-select v-model="form.runtime_type"><el-option label="Generic Runtime（其他模型）" value="generic" /><el-option label="Claude Runtime" value="claude" /></el-select>
                </el-form-item>
                <el-form-item label="最大轮数" :class="mark('max_turns')"><el-input-number v-model="form.max_turns" :min="1" :max="50" /></el-form-item>
                <el-form-item label="工具权限" :class="mark('permission_policy')">
                  <el-select v-model="form.permission_policy"><el-option label="按工具自己的设置" value="tool_default" /><el-option label="每次都要用户确认" value="confirm_all" /><el-option label="禁用全部工具" value="no_tools" /></el-select>
                </el-form-item>
                <el-form-item label="也共享给这些团队" :class="mark('grant_team_ids')">
                  <el-select v-model="form.grant_team_ids" multiple collapse-tags placeholder="只给归属团队"><el-option v-for="t in shareable" :key="t.id" :label="t.name" :value="t.id" /></el-select>
                </el-form-item>
              </div>
            </el-collapse-item>
          </el-collapse>
        </el-form>
      </section>
      <section class="right">
        <el-tabs v-model="tab" class="tabs">
          <el-tab-pane label="调试" name="debug">
            <DebugPanel v-if="agent.status !== 'archived'" :agent="agent" :dirty="dirty" :save="save" />
            <p v-else class="muted pad">已归档的 Agent 不能调试。</p>
          </el-tab-pane>
          <el-tab-pane label="检查结果" name="check" lazy><CheckPanel :agent-id="agent.id" :revision="agent.revision" :dirty="dirty" /></el-tab-pane>
          <el-tab-pane label="版本" name="versions" lazy>
            <div class="pad"><VersionsPanel :agent="agent" :before-restore="beforeRestore" @changed="refresh" /></div>
          </el-tab-pane>
        </el-tabs>
      </section>
    </div>
    <AgentPublish v-model="publishing" @published="refresh" />
    <AgentCopy v-model="copying" />
    <el-dialog v-model="newRoute.open" title="新建路由" width="460px" append-to-body>
      <p class="muted">路由决定草稿、新发布和调试用哪个模型。只有能管理模型的人能建，不会自动建。</p>
      <el-form label-position="top">
        <el-form-item label="编码"><el-input v-model="newRoute.code" /></el-form-item>
        <el-form-item label="名称"><el-input v-model="newRoute.name" /></el-form-item>
        <el-form-item label="指向模型"><el-select v-model="newRoute.deployment_id"><el-option v-for="d in deployments" :key="d.id" :label="`${d.name}（${d.provider_name}）`" :value="d.id" /></el-select></el-form-item>
      </el-form>
      <template #footer><el-button @click="newRoute.open = false">取消</el-button><el-button type="primary" :disabled="!newRoute.code || !newRoute.name || !newRoute.deployment_id" @click="createRoute">创建并选用</el-button></template>
    </el-dialog>
  </div>
</template>
<style scoped>
.wb { display: flex; flex-direction: column; height: 100%; min-height: 0; }
.top { display: flex; align-items: center; gap: 10px; padding: 10px 16px; border-bottom: 1px solid var(--line); flex-wrap: wrap; background: var(--panel); }
.top h1 { font-size: 18px; margin: 0; }
.state { max-width: 360px; overflow: hidden; text-overflow: ellipsis; }
.grow { flex: 1; }
.body { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(420px, 1fr) minmax(420px, 1fr); }
.left { overflow: auto; padding: 12px 16px; border-right: 1px solid var(--line); }
.right { display: flex; flex-direction: column; min-height: 0; background: var(--panel); }
.tabs { flex: 1; display: flex; flex-direction: column; min-height: 0; padding: 0 8px; }
.tabs :deep(.el-tabs__content) { flex: 1; min-height: 0; overflow: auto; }
.tabs :deep(.el-tab-pane) { height: 100%; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 0 16px; }
.pad { padding: 12px; }
.conflict { outline: 2px solid var(--el-color-danger); outline-offset: 2px; border-radius: 4px; }
</style>
