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
import type { Me, UsableAgent } from '@/types'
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
  const open = async (visible: boolean) => {
    vi.spyOn(api.executionApi, 'detail').mockResolvedValue({ id: 'e', status: 'COMPLETED', is_owner: visible, content_visible: visible, result: null } as never)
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
})
