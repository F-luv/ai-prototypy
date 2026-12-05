import { flushPromises, mount } from '@vue/test-utils'
import * as Icons from '@element-plus/icons-vue'
import ElementPlus from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/http'
import * as api from '@/api'
import ExecutionDrawer from '@/components/ExecutionDrawer.vue'
import PageTable from '@/components/PageTable.vue'
import router from '@/router'
import { useAuth } from '@/stores/auth'
import { useChat } from '@/stores/chat'
import { newRun } from '@/stores/run'
import type { Agent, Deployment, Me, Provider, RouteChoice, UsableAgent } from '@/types'
import AgentCreate from '@/views/agents/AgentCreate.vue'
import AgentPublish from '@/views/agents/AgentPublish.vue'
import AgentVersions from '@/views/agents/AgentVersions.vue'
import AgentWorkbench from '@/views/agents/AgentWorkbench.vue'
import DebugPanel from '@/views/agents/workbench/DebugPanel.vue'
import ModelPicker from '@/views/agents/workbench/ModelPicker.vue'
import ParamsEditor from '@/views/agents/workbench/ParamsEditor.vue'
import Deployments from '@/views/models/Deployments.vue'
import Providers from '@/views/models/Providers.vue'
import Teams from '@/views/system/Teams.vue'
import Login from '@/views/Login.vue'
import ChatPanel from '@/views/workbench/ChatPanel.vue'

const me = (permissions: string[], extra = {}): Me => ({ id: 'u', username: 'u', display_name: 'U', email: null, must_change_password: false, permissions, teams: [], ...extra })
const render = (c: Parameters<typeof mount>[0], o = {}) =>
  mount(c, { global: { plugins: [ElementPlus, router], components: { ...Icons } }, attachTo: document.body, ...o })

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
})

describe('路由守卫', () => {
  it('未登录去登录页', async () => {
    const a = useAuth()
    a.loaded = true
    await router.push('/models')
    expect(router.currentRoute.value.name).toBe('login')
    expect(router.currentRoute.value.query.next).toBe('/models')
  })
  it('普通用户打不开管理页', async () => {
    const a = useAuth()
    a.loaded = true
    a.me = me(['agent:use'])
    await router.push('/system')
    expect(router.currentRoute.value.name).toBe('workbench')
  })
  it('初始密码没改就只能去改密码', async () => {
    const a = useAuth()
    a.loaded = true
    a.me = me(['agent:use'], { must_change_password: true })
    await router.push('/executions')
    expect(router.currentRoute.value.name).toBe('password')
  })
})

describe('团队负责人', () => {
  const lead = { teams: [{ id: 't', name: '一队', member_role: 'lead' }] }
  it('能进系统管理，普通成员不能', async () => {
    const a = useAuth()
    a.loaded = true
    a.me = me(['agent:use'], lead)
    await router.push('/system')
    expect(router.currentRoute.value.name).toBe('system')
  })
  it('只看到加减成员，不能建团队或改负责人', async () => {
    useAuth().me = me(['agent:use'], lead)
    vi.spyOn(api.systemApi, 'teams').mockResolvedValue({ items: [{ id: 't', name: '一队', code: 'a', description: '', status: 'active', created_at: '', member_count: 2 }], total: 1, page: 1, size: 20 })
    vi.spyOn(api.systemApi, 'members').mockResolvedValue([
      { user_id: 'x', username: 'other-lead', display_name: '另一负责人', member_role: 'lead' },
      { user_id: 'y', username: 'plain', display_name: '成员乙', member_role: 'member' },
    ])
    const w = render(Teams)
    await flushPromises()
    expect(w.text()).not.toContain('新建团队')
    await w.findAll('button').find((b) => b.text() === '成员')!.trigger('click')
    await flushPromises()
    const body = document.body.textContent ?? ''
    expect(body).toContain('另一负责人')
    expect(body.split('移出').length - 1).toBe(1)
  })
})

describe('登录页', () => {
  it('显示后端返回的错误', async () => {
    vi.spyOn(api.authApi, 'login').mockRejectedValue(new ApiError('账号或密码错误', 'LOGIN_FAILED', 401))
    const w = render(Login)
    const [u, p] = w.findAll('input')
    await u.setValue('a')
    await p.setValue('b')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.text()).toContain('账号或密码错误')
  })
})

describe('聊天面板', () => {
  function setup() {
    const chat = useChat()
    chat.agents = [{ id: 'a', name: '助手', description: '', runtime_type: 'generic', version_no: 1, model_name: 'm', tool_names: [], team_ids: ['t'] } as UsableAgent]
    chat.agentId = 'a'
    return { chat, w: render(ChatPanel) }
  }
  it('回车发送，Shift+回车和输入法选词不发送', async () => {
    const { chat, w } = setup()
    const send = vi.spyOn(chat, 'send').mockResolvedValue()
    const t = w.find('textarea')
    await t.setValue('你好')
    await t.trigger('keydown', { key: 'Enter', shiftKey: true })
    await t.trigger('keydown', { key: 'Enter', isComposing: true })
    expect(send).not.toHaveBeenCalled()
    await t.trigger('keydown', { key: 'Enter' })
    expect(send).toHaveBeenCalledWith('你好')
  })
  it('发送失败把内容还给用户', async () => {
    const { chat, w } = setup()
    vi.spyOn(chat, 'send').mockRejectedValue(new Error('x'))
    const t = w.find('textarea')
    await t.setValue('重要内容')
    await t.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect((t.element as HTMLTextAreaElement).value).toBe('重要内容')
  })
  it('点停止后显示“停止中”，不会直接说已停止', async () => {
    const { chat, w } = setup()
    vi.spyOn(api.executionApi, 'cancel').mockResolvedValue({ status: 'RUNNING', message: '' })
    chat.run = newRun({ id: 'e', status: 'RUNNING', error_message: null, cancel_requested_at: null })
    await flushPromises()
    await w.findAll('button').find((b) => b.text().includes('停止'))!.trigger('click')
    await flushPromises()
    expect(w.text()).toContain('停止中')
    expect(w.text()).not.toContain('执行已停止')
  })
  it('等待确认时可以同意或拒绝', async () => {
    const { chat, w } = setup()
    const decide = vi.spyOn(api.executionApi, 'decide').mockResolvedValue(null)
    chat.run = newRun({ id: 'e', status: 'WAITING_APPROVAL', error_message: null, cancel_requested_at: null })
    chat.run.pendingApproval = { toolCallId: 't1', toolName: 'add' }
    await flushPromises()
    await w.findAll('button').find((b) => b.text() === '同意')!.trigger('click')
    expect(decide).toHaveBeenCalledWith('e', 't1', 'approve')
  })
})

describe('统一表格', () => {
  it('搜索时回到第一页并带上关键字', async () => {
    const load = vi.fn(async () => ({ items: [{ id: 1 }], total: 1, page: 1, size: 20 }))
    const w = render(PageTable as never, { props: { load, searchable: '搜索' } })
    await flushPromises()
    await w.find('input').setValue('abc')
    await w.find('input').trigger('keyup.enter')
    await flushPromises()
    expect(load).toHaveBeenLastCalledWith({ page: 1, size: 20, keyword: 'abc' })
  })
})

describe('执行详情', () => {
  const call = { id: 't', tool_name: 'add', server_code: 'demo', status: 'SUCCESS', error_message: null, duration_ms: 5, created_at: '', execution_id: 'e' }
  const open = async (visible: boolean, extra: Record<string, unknown> = {}) => {
    vi.spyOn(api.executionApi, 'detail').mockResolvedValue({ id: 'e', status: 'COMPLETED', is_owner: visible, content_visible: visible, result: null, ...extra } as never)
    vi.spyOn(api.executionApi, 'toolCalls').mockResolvedValue([{ ...call, arguments: visible ? { q: '我的参数' } : null, result: visible ? '我的结果' : null }])
    vi.spyOn(api.executionApi, 'modelCalls').mockResolvedValue([])
    vi.spyOn(api.executionApi, 'events').mockResolvedValue([])
    const w = render(ExecutionDrawer as never, { props: { modelValue: null } })
    await w.setProps({ modelValue: 'e' } as never)
    await flushPromises()
    const text = document.body.textContent ?? ''
    w.unmount()
    return text
  }
  it('本人能看参数和结果', async () => {
    const text = await open(true)
    expect(text).toContain('我的参数')
    expect(text).toContain('我的结果')
  })
  it('管理者只看到工具名和状态', async () => {
    const text = await open(false)
    expect(text).toContain('demo / add')
    expect(text).toContain('参数和结果只有本人能看')
  })
  it('没有模型配置记录时不说成已经调用过模型', async () => {
    expect(await open(true, { status: 'QUEUED', model_trace: null })).toContain('还没开跑')
    const done = await open(true, { status: 'FAILED', model_trace: null })
    expect(done).toContain('没有记录')
    expect(done).toContain('没有调用模型')
    expect(await open(true, { model_trace: { model_name: 'm', api_protocol: 'openai_chat', timeout_seconds: 30, fingerprint: 'abc' } })).toContain('看下面的“模型调用”')
  })
})

describe('版本恢复', () => {
  const agent = { id: 'a', name: '助手', status: 'enabled', current_version_no: 1 }
  const version = { id: 'v1', version_no: 1, runtime_type: 'generic', system_prompt: '', max_turns: 10, permission_policy: 'tool_default', tools: [], skills: [], release_note: '', created_at: '2026-01-01T00:00:00Z', model: null }
  const open = async (plan: Record<string, unknown>) => {
    vi.spyOn(api.agentApi, 'versions').mockResolvedValue([version] as never)
    vi.spyOn(api.agentApi, 'restorePreview').mockResolvedValue({ version_no: 1, revision: 3, digest: 'dg', ...plan } as never)
    const restore = vi.spyOn(api.agentApi, 'restore').mockResolvedValue(agent as never)
    const w = render(AgentVersions as never, { props: { modelValue: null } })
    await w.setProps({ modelValue: agent } as never)
    await flushPromises()
    ;[...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === '恢复为草稿')!.click()
    await flushPromises()
    const confirm = [...document.querySelectorAll('button')].reverse().find((b) => b.textContent?.trim() === '确认恢复')!
    return { w, restore, confirm }
  }
  it('原路由查不到：说明原因，不能确认', async () => {
    const { w, confirm } = await open({ blocked: '原来的模型路由查不到了，不能恢复这个版本', items: [{ kind: 'model', status: 'missing', name: '原来的模型路由', detail: '查不到了' }] })
    expect(document.body.textContent).toContain('不能恢复这个版本')
    expect(confirm.disabled).toBe(true)
    w.unmount()
  })
  it('能恢复：带上预览时的 revision 和摘要提交；提醒项显示出来', async () => {
    const { w, restore, confirm } = await open({ blocked: null, items: [{ kind: 'model', status: 'warn', name: '模型甲', detail: '模型还没有配置 API Key' }] })
    expect(document.body.textContent).toContain('需要注意')
    expect(confirm.disabled).toBe(false)
    confirm.click()
    await flushPromises()
    expect(restore).toHaveBeenCalledWith('a', 'v1', 3, 'dg')
    w.unmount()
  })
})

describe('模型中心', () => {
  const page = <T,>(items: T[]) => ({ items, total: items.length, page: 1, size: 20 })
  const provider: Provider = { id: 'p', name: '供应商甲', provider_type: 'deepseek', api_protocol: 'openai_chat', base_url: 'https://a.com', status: 'enabled', has_credential: true, api_key_masked: '****1234' }
  const deployment: Deployment = {
    id: 'd', provider_id: 'p', provider_name: '供应商甲', provider_type: 'deepseek', api_protocol: 'openai_chat', runtime_type: 'generic', name: '模型甲', model_name: 'm',
    model_type: 'chat', capabilities: ['tools', 'vision'], status: 'enabled', max_output_tokens: null, temperature: 0.5, timeout_seconds: null, scope: 'team', team_ids: ['t'],
    test_state: 'stale', verified_capabilities: {}, last_test_at: '2026-01-01T00:00:00Z', last_test_ok: true, last_test_message: '连接成功', last_test_code: 'OK', last_test_latency_ms: 5,
  }
  const click = async (text: string) => {
    ;[...document.querySelectorAll('button')].reverse().find((b) => b.textContent?.trim() === text)!.click()
    await flushPromises()
  }
  beforeEach(() => {
    document.body.innerHTML = ''
    vi.spyOn(api.modelApi, 'providers').mockResolvedValue(page([provider]))
    vi.spyOn(api.systemApi, 'teamOptions').mockResolvedValue([{ id: 't', name: '一队' }])
  })

  it('打开列表不会测试模型；改过配置显示需重新测试；没验证的能力不冒充已确认', async () => {
    const test = vi.spyOn(api.modelApi, 'testDeployment')
    vi.spyOn(api.modelApi, 'deployments').mockResolvedValue(page([deployment, { ...deployment, id: 'd2', test_state: 'passed', verified_capabilities: { tools: true } }]))
    const w = render(Deployments)
    await flushPromises()
    expect(test).not.toHaveBeenCalled()
    expect(w.text()).toContain('需重新测试')
    expect(w.text()).toContain('1 个团队')
    expect(w.findAll('[title="已通过测试确认"]')).toHaveLength(1)
    expect(w.findAll('[title="管理员声明，还没验证"]')).toHaveLength(3)
  })
  it('新建模型默认没有授权任何团队；没授权的显示未授权', async () => {
    vi.spyOn(api.modelApi, 'deployments').mockResolvedValue(page([{ ...deployment, team_ids: [] }]))
    const create = vi.spyOn(api.modelApi, 'createDeployment').mockResolvedValue(null)
    const w = render(Deployments)
    await flushPromises()
    expect(w.text()).toContain('未授权')
    await click('添加模型')
    const inputs = [...document.querySelectorAll<HTMLInputElement>('.el-dialog .el-form-item.is-required input:not([role=combobox])')]
    for (const i of inputs) { i.value = 'm'; i.dispatchEvent(new Event('input')) }
    await click('保存')
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ provider_id: 'p', scope: 'team', team_ids: [] }))
  })
  it('编辑模型会带上授权和参数，不改供应商', async () => {
    vi.spyOn(api.modelApi, 'deployments').mockResolvedValue(page([deployment]))
    const update = vi.spyOn(api.modelApi, 'updateDeployment').mockResolvedValue(null)
    render(Deployments)
    await flushPromises()
    await click('编辑')
    await click('保存')
    // 第一次提交不带确认凭证，出错先不弹提示，由“确认影响”的流程决定
    expect(update).toHaveBeenCalledWith('d', { name: '模型甲', model_name: 'm', model_type: 'chat', capabilities: ['tools', 'vision'], scope: 'team', team_ids: ['t'], max_output_tokens: null, temperature: 0.5, timeout_seconds: null }, { silent: true })
  })
  it('改模型会影响已发布的 Agent：先列出影响，确认后带上凭证再提交', async () => {
    vi.spyOn(api.modelApi, 'deployments').mockResolvedValue(page([deployment]))
    const impact = { token: 'tok', immediate: [{ agent_id: 'a', code: 'a', name: '客服助手', version_no: 3, kind: 'published' }], potential: [], others: true }
    const update = vi.spyOn(api.modelApi, 'updateDeployment')
      .mockRejectedValueOnce(new ApiError('要确认', 'MODEL_CHANGE_NEEDS_CONFIRM', 409, '', impact))
      .mockResolvedValue(null)
    render(Deployments)
    await flushPromises()
    await click('编辑')
    await click('保存')
    expect(document.body.textContent).toContain('客服助手（v3）')
    expect(document.body.textContent).toContain('还有你看不到的 Agent')
    expect(document.body.textContent).toContain('马上受影响（正在使用）')
    expect(document.body.textContent).toContain('会拒绝新的执行')
    expect(document.body.textContent).toContain('直到重新发布与新配置一致的版本')
    expect(update).toHaveBeenCalledTimes(1)
    await click('确认修改')
    expect(update).toHaveBeenCalledTimes(2)
    expect(update.mock.calls[1]![1]).toMatchObject({ confirm_token: 'tok' })
  })
  it('不填密钥就不发送；改地址必须重填；关闭弹窗清掉密钥', async () => {
    const update = vi.spyOn(api.modelApi, 'updateProvider').mockResolvedValue(null)
    render(Providers)
    await flushPromises()
    const input = (n: number) => [...document.querySelectorAll<HTMLInputElement>('.el-dialog input')].filter((i) => !i.readOnly && i.getAttribute('role') !== 'combobox')[n]!
    const fill = async (n: number, v: string) => { input(n).value = v; input(n).dispatchEvent(new Event('input')); await flushPromises() }
    await click('编辑')
    await click('保存')
    expect(update).toHaveBeenLastCalledWith('p', { name: '供应商甲', base_url: 'https://a.com' }, { silent: true })
    await click('编辑')
    await fill(1, 'https://b.com')
    await click('保存')
    expect(update).toHaveBeenCalledTimes(1)
    await fill(2, 'sk-typed-key')
    await click('取消')
    await new Promise((r) => setTimeout(r, 400))
    await click('编辑')
    expect(input(2).value).toBe('')
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain('sk-typed-key')
  })
  it('清除密钥要先确认，调用单独的接口', async () => {
    const clear = vi.spyOn(api.modelApi, 'clearCredential').mockResolvedValue(null)
    render(Providers)
    await flushPromises()
    await click('清除密钥')
    expect(clear).not.toHaveBeenCalled()
    await click('OK')
    expect(clear).toHaveBeenCalledWith('p')
  })
})

describe('Agent 工作台', () => {
  const agent: Agent = {
    id: 'a', team_id: 't', team_name: '一队', code: 'calc', name: '计算助手', description: '', status: 'enabled', runtime_type: 'generic',
    model_route_id: 'r', system_prompt: '原来的', max_turns: 10, permission_policy: 'tool_default', tool_ids: [], skill_ids: [], grant_team_ids: [],
    current_version_no: 2, updated_at: '2026-01-01T00:00:00Z', archived_at: null, revision: 3, has_unpublished_changes: false, model_changed: false,
    model_params: {}, variables: [], opening: '',
  }
  const support = { temperature: { status: 'unverified', note: '协议允许' }, max_output_tokens: { status: 'unverified', cap: 1000, note: '不能超过 1000' } } as const
  const route: RouteChoice = {
    id: 'r', code: 'r', name: '路由甲', is_default: true, deployment_id: 'd', deployment_name: '模型甲', model_name: 'm', provider_name: 'p', runtime_type: 'generic',
    usable: true, errors: [], warnings: [], key: 'ok', test_state: 'passed', tool_calls: 'verified', params: support as never, bound: true,
  }
  const clickText = async (text: string) => {
    ;[...document.querySelectorAll('button')].reverse().find((b) => b.textContent?.trim() === text)!.click()
    await flushPromises()
  }
  beforeEach(() => {
    document.body.innerHTML = ''
    vi.spyOn(api.systemApi, 'teamOptions').mockResolvedValue([])
    vi.spyOn(api.agentApi, 'resourceOptions').mockResolvedValue({ team: { id: 't', name: '一队' }, runtime_type: 'generic', share_team_ids: [], routes: [route], tools: [], skills: [], can_create_route: false })
    vi.spyOn(api.chatApi, 'latestTest').mockResolvedValue({ id: 'c', title: '测试', agent_id: 'a', agent_name: '计算助手', team_id: 't', is_test: true, updated_at: '' })
    vi.spyOn(api.chatApi, 'messages').mockResolvedValue([])
    vi.spyOn(api.chatApi, 'executions').mockResolvedValue([])
  })

  it('编辑冲突：保留输入，标出两边都改过的字段，不自动覆盖', async () => {
    const detail = vi.spyOn(api.agentApi, 'detail').mockResolvedValueOnce(agent).mockResolvedValue({ ...agent, revision: 4, system_prompt: '别人改的' })
    const update = vi.spyOn(api.agentApi, 'update').mockRejectedValue(new ApiError('草稿已经被别人改过', 'AGENT_EDIT_CONFLICT', 409))
    const auth = useAuth()
    auth.loaded = true
    auth.me = me(['agent:manage', 'agent:use'], { teams: [{ id: 't', name: '一队' }] })
    await router.push('/agents/a')
    expect(router.currentRoute.value.name).toBe('agent-workbench')
    const w = render(AgentWorkbench)
    await flushPromises()
    await w.find('.left textarea').setValue('我改的')
    expect(document.body.textContent).toContain('未保存：系统提示词')
    await clickText('保存草稿')
    expect(update.mock.calls[0]![1]).toMatchObject({ system_prompt: '我改的', expected_revision: 3 })
    expect(document.body.textContent).toContain('草稿已经被别人改过（现在是 rev 4）')
    expect(document.body.textContent).toContain('你和别人都改了：系统提示词')
    expect((w.find('.left textarea').element as HTMLTextAreaElement).value).toBe('我改的')
    await clickText('载入最新并保留我的修改')
    expect((w.find('.left textarea').element as HTMLTextAreaElement).value).toBe('我改的')
    expect(document.body.textContent).toContain('草稿 rev 4')
    expect(w.find('.conflict').exists()).toBe(true)
    expect(update).toHaveBeenCalledTimes(1)
    expect(detail).toHaveBeenCalledTimes(2)
    w.unmount()
  })

  it('调试有未保存的修改：按钮写着“保存并发送”，保存成功才发送，并带上新的 revision', async () => {
    const send = vi.spyOn(api.chatApi, 'send').mockResolvedValue({ message: { id: 'm', seq: 1, role: 'user', content: '你好', execution_id: null, created_at: '' }, execution: { id: 'e', conversation_id: 'c', status: 'QUEUED' } } as never)
    vi.spyOn(api.executionApi, 'events').mockResolvedValue([])
    const save = vi.fn().mockResolvedValueOnce(null).mockResolvedValue(7)
    const w = render(DebugPanel, { props: { agent, dirty: true, save } })
    await flushPromises()
    expect(document.body.textContent).toContain('发送时会先保存')
    const box = w.find('footer textarea')
    await box.setValue('你好')
    await clickText('保存并发送')
    expect(send).not.toHaveBeenCalled()
    expect((box.element as HTMLTextAreaElement).value).toBe('你好')
    await clickText('保存并发送')
    expect(save).toHaveBeenCalledTimes(2)
    expect(send).toHaveBeenCalledWith('c', '你好', 7)
    useChat().leave()
    w.unmount()
  })

  it('发布并同时启用：发布成功、启用失败时如实说明，仍是停用', async () => {
    vi.spyOn(api.agentApi, 'check').mockResolvedValue({ draft: { ok: true, errors: [], warnings: [] }, current: null })
    vi.spyOn(api.agentApi, 'diff').mockResolvedValue({ base: 'v1', target: '草稿', changes: [{ field: 'system_prompt', label: '系统提示词', before: 'a', after: 'b' }] })
    const publish = vi.spyOn(api.agentApi, 'publish').mockResolvedValue({ version_no: 2 } as never)
    vi.spyOn(api.agentApi, 'enable').mockRejectedValue(new ApiError('不能启用：模型还没有配置 API Key', 'AGENT_CHECK_FAILED', 400))
    const w = render(AgentPublish as never, { props: { modelValue: null } })
    await w.setProps({ modelValue: { ...agent, status: 'disabled' } } as never)
    await flushPromises()
    expect(document.body.textContent).toContain('和线上版本相比改了：系统提示词')
    const box = [...document.querySelectorAll('label.el-checkbox')].find((l) => l.textContent?.includes('发布后同时启用'))!
    expect(box.classList.contains('is-checked')).toBe(false)
    ;(box as HTMLElement).click()
    await flushPromises()
    await clickText('发布并启用')
    expect(publish).toHaveBeenCalledWith('a', '', 3)
    expect(document.body.textContent).toContain('已发布 v2，但启用失败：不能启用：模型还没有配置 API Key。Agent 仍是停用状态')
    w.unmount()
  })

  it('新建时换运行时：先清掉原来的模型，新列表回来前不能创建，过时的回应不用', async () => {
    const auth = useAuth()
    auth.me = me(['agent:manage', 'system:admin'], { teams: [{ id: 't', name: '一队' }] })
    vi.spyOn(api.systemApi, 'teamOptions').mockResolvedValue([{ id: 't', name: '一队' }])
    const claude: RouteChoice = { ...route, id: 'rc', deployment_name: 'Claude 主力', runtime_type: 'claude' }
    let release: (v: unknown) => void = () => {}
    vi.spyOn(api.agentApi, 'resourceOptions')
      .mockResolvedValueOnce({ team: { id: 't', name: '一队' }, runtime_type: 'generic', share_team_ids: [], routes: [route], tools: [], skills: [], can_create_route: false })
      .mockImplementationOnce(() => new Promise((r) => { release = r }) as never)
    const create = vi.spyOn(api.agentApi, 'create')
    const w = render(AgentCreate as never, { props: { modelValue: false } })
    await w.setProps({ modelValue: true } as never)
    await flushPromises()
    const button = () => [...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === '创建并进入工作台')!
    expect(button().disabled).toBe(false)
    ;([...document.querySelectorAll('label.el-radio')].find((l) => l.textContent?.includes('Claude Runtime')) as HTMLElement).click()
    await flushPromises()
    expect(button().disabled).toBe(true)
    button().click()
    await flushPromises()
    expect(create).not.toHaveBeenCalled()
    release({ team: { id: 't', name: '一队' }, runtime_type: 'claude', share_team_ids: [], routes: [claude], tools: [], skills: [], can_create_route: false })
    await flushPromises()
    expect(button().disabled).toBe(false)
    expect(document.body.textContent).toContain('Claude 主力')
    w.unmount()
  })

  it('模型选择：先看模型名；不能用的灰掉并说明原因和怎么办', async () => {
    const bad: RouteChoice = { ...route, id: 'r2', usable: false, bound: true, errors: [{ code: 'MODEL_NOT_GRANTED', message: '没授权给归属团队“一队”', hint: '请模型管理员授权给这个团队' }] }
    render(ModelPicker, { props: { modelValue: 'r2', routes: [route, bad], needsTools: true, canCreateRoute: false } })
    await flushPromises()
    expect(document.body.textContent).toContain('没授权给归属团队“一队”')
    expect(document.body.textContent).toContain('请模型管理员授权给这个团队')
    expect(document.body.textContent).not.toContain('新建路由')
  })

  it('模型参数：不支持的不能填，协议允许的标成未验证，最大输出写明上限', async () => {
    render(ParamsEditor, { props: { modelValue: {}, support: { ...support, temperature: { status: 'unsupported', note: 'Claude Runtime 不支持设置 Temperature' } } } })
    await flushPromises()
    expect(document.body.textContent).toContain('Claude Runtime 不支持设置 Temperature')
    expect((document.querySelector('.el-input-number input') as HTMLInputElement).disabled).toBe(true)
    document.body.innerHTML = ''
    render(ParamsEditor, { props: { modelValue: {}, support } })
    await flushPromises()
    expect(document.body.textContent).toContain('（未验证）')
    expect(document.body.textContent).toContain('不能超过 1000')
  })

  it('普通用户：新会话先填输入变量；开场白只显示，不当成消息', async () => {
    const chat = useChat()
    chat.agents = [{ id: 'a', name: '客服', description: '', runtime_type: 'generic', version_no: 1, model_name: 'm', tool_names: [], team_ids: ['t'],
      variables: [{ name: 'city', label: '城市', type: 'text', required: true, default: null, options: [], max_length: 20, description: '' }], opening: '您好，请问要咨询什么？' }]
    chat.agentId = 'a'
    render(ChatPanel)
    await flushPromises()
    expect(document.body.textContent).toContain('您好，请问要咨询什么？')
    expect(document.body.textContent).toContain('不发给模型')
    expect(document.body.textContent).toContain('城市')
    expect(chat.messages).toEqual([])
  })
})

describe('收回模型授权', () => {
  const deployment = {
    id: 'd', provider_id: 'p', provider_name: '供应商甲', provider_type: 'deepseek', api_protocol: 'openai_chat', runtime_type: 'generic', name: '模型甲', model_name: 'm',
    model_type: 'chat', capabilities: ['tools'], status: 'enabled', max_output_tokens: null, temperature: null, timeout_seconds: null, scope: 'team', team_ids: ['t'],
    test_state: 'passed', verified_capabilities: {}, last_test_at: null, last_test_ok: null, last_test_message: null, last_test_code: null, last_test_latency_ms: null,
  } as Deployment
  const click = async (text: string) => {
    ;[...document.querySelectorAll('button')].reverse().find((b) => b.textContent?.trim() === text)!.click()
    await flushPromises()
  }
  it('只是提示会影响哪些 Agent：可以先不改，也可以一键仍然收回', async () => {
    document.body.innerHTML = ''
    vi.spyOn(api.modelApi, 'providers').mockResolvedValue({ items: [], total: 0, page: 1, size: 20 })
    vi.spyOn(api.systemApi, 'teamOptions').mockResolvedValue([{ id: 't', name: '一队' }])
    vi.spyOn(api.modelApi, 'deployments').mockResolvedValue({ items: [deployment], total: 1, page: 1, size: 20 })
    const users = vi.spyOn(api.modelApi, 'deploymentUsers').mockResolvedValue({ agents: [{ id: 'a', code: 'a', name: '客服助手' }], others: false })
    const update = vi.spyOn(api.modelApi, 'updateDeployment').mockResolvedValue(null)
    render(Deployments)
    await flushPromises()
    await click('编辑')
    ;(document.querySelector('.el-dialog .el-tag__close') as HTMLElement).click()
    await flushPromises()
    await click('保存')
    expect(users).toHaveBeenCalledWith('d', [])
    expect(document.body.textContent).toContain('收回授权后，这些 Agent 会马上用不了这个模型')
    expect(document.body.textContent).toContain('客服助手')
    await click('先不改')
    expect(update).not.toHaveBeenCalled()
    await click('保存')
    await click('仍然收回')
    expect(update).toHaveBeenCalledTimes(1)
  })
})
