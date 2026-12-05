// 2.3.3 Agent 工作台的浏览器专项验收。
// 不要直接运行，用 `scripts/acceptance.sh --workbench`：它建一套独立的临时环境，先跑 acceptance.mjs 准备数据，
// 再跑本脚本，最后删掉整套临时环境。依赖 acceptance.mjs 留下的数据（admin、alice、bob 的密码已改成 E2e-passw0rd，
// 一队有“DeepSeek 主力”“Claude 主力”模型和同名路由、add 工具，“通用助手”“计算助手”已启用）。
// 只用合成数据、假模型（fake-llm）和假密钥。只读查询一次临时数据库（数调试版本），查之前核对目标容器是这次运行创建的。
// 关键路径用计数器实际测量点击、输入和页面切换次数，结果写进 workbench-clicks.json。
import { execFileSync } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const BASE = process.env.BASE_URL
const PROJECT = process.env.E2E_COMPOSE_PROJECT ?? ''
const DB = process.env.E2E_DB_CONTAINER ?? ''
const STARTED = Number(process.env.E2E_STARTED)
if (!BASE || !/^aap-e2e(-|$)/.test(PROJECT) || !/^[0-9a-f]{12,64}$/.test(DB) || !STARTED) {
  console.error('请用 scripts/acceptance.sh --workbench 运行')
  process.exit(2)
}
function verifyDb() {
  const out = execFileSync('docker', ['inspect', '-f',
    '{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}|{{index .Config.Labels "com.docker.compose.project.working_dir"}}|{{.Created}}', DB]).toString().trim()
  const [project, service, dir, created] = out.split('|')
  if (project !== PROJECT || service !== 'postgres' || dir !== process.cwd() || Date.parse(created) / 1000 < STARTED - 5) {
    throw new Error(`目标数据库容器不是这次运行创建的临时数据库，拒绝访问：${out}`)
  }
}
try { verifyDb() } catch (e) { console.error(e.message); process.exit(2) }
const sql = (q) => { verifyDb(); return execFileSync('docker', ['exec', DB, 'psql', '-U', 'aap', '-d', 'aap', '-tA', '-c', q]).toString().trim() }

const SHOTS = process.argv[2]
const PW = 'E2e-passw0rd'
const ACTIVE = ['PENDING', 'QUEUED', 'RUNNING', 'WAITING_APPROVAL']
const results = []
const clicks = {}
const errors = []
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const assert = (c, m) => { if (!c) throw new Error(m) }
const browser = await chromium.launch()

async function newUser() {
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 960 }, locale: 'zh-CN' })
  const page = await ctx.newPage()
  page.setDefaultTimeout(15000)
  page.on('pageerror', (e) => errors.push(String(e)))
  const req = async (method, path, data) => {
    const r = await ctx.request.fetch(`${BASE}/api/v1${path}`, { method, data, headers: { 'X-Requested-With': 'aap' } })
    const body = await r.json().catch(() => ({}))
    return { status: r.status(), data: body.data, body }
  }
  const call = async (method, path, data) => {
    const r = await req(method, path, data)
    assert(r.status === 200, `${method} ${path} 期望 200 实际 ${r.status} ${JSON.stringify(r.body)}`)
    return r.data
  }
  return { ctx, page, req, call }
}
async function login(page, user) {
  await page.goto(`${BASE}/login`)
  await page.getByPlaceholder('账号').fill(user)
  await page.getByPlaceholder('密码').fill(PW)
  await page.getByRole('button', { name: '登录' }).click()
  await page.waitForURL(/workbench/)
}
const shot = (page, name) => SHOTS && page.screenshot({ path: `${SHOTS}/workbench-${name}.png` })
async function step(id, name, fn) {
  try {
    const note = await fn()
    results.push({ id, name, ok: true, note: note ?? '' })
    console.log(`✓ ${id} ${name}${note ? `：${note}` : ''}`)
  } catch (e) {
    results.push({ id, name, ok: false, note: e.message })
    console.log(`✗ ${id} ${name}：${e.message}`)
    if (SHOTS) for (const [j, c] of browser.contexts().entries()) for (const [i, x] of c.pages().entries()) await x.screenshot({ path: `${SHOTS}/workbench-fail-${id}-${j}${i}.png` }).catch(() => {})
  }
}
/** 记录一条操作路径实际用了几次点击、几次输入、切换了几个页面或弹窗 */
function meter(name) {
  const m = { clicks: 0, inputs: 0, surfaces: [] }
  clicks[name] = m
  return {
    click: async (loc) => { m.clicks++; await loc.click() },
    fill: async (loc, text) => { m.inputs++; await loc.fill(text) },
    surface: (s) => m.surfaces.push(s),
    done: () => `点击 ${m.clicks} 次、输入 ${m.inputs} 处、经过 ${m.surfaces.length} 个页面或弹窗（${m.surfaces.join(' → ')}）`,
  }
}

const admin = await newUser()
const p = admin.page
const alice = await newUser()
const dave = await newUser()
let gen, calc, teamA, teamB, wb

async function waitRun(user, eid) {
  let e = await user.call('GET', `/executions/${eid}`)
  for (let i = 0; i < 60 && ACTIVE.includes(e.status); i++) { await sleep(500); e = await user.call('GET', `/executions/${eid}`) }
  return e
}
const left = () => p.locator('.left')
const right = () => p.locator('.right')
const testVersions = (agentId) => Number(sql(`SELECT count(*) FROM agent_version WHERE agent_id = '${agentId}' AND kind = 'test'`))
async function openWorkbench(page, agentId, tab = '') {
  await page.goto(`${BASE}/agents/${agentId}${tab ? `?tab=${tab}` : ''}`)
  await page.locator('.wb .top h1').waitFor()
}
async function section(page, title) {
  const header = page.locator('.left .el-collapse-item__header', { hasText: title })
  if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click()
}

try {
  await step('准备', '登录、准备开发者账号和数据', async () => {
    await login(p, 'admin')
    await login(alice.page, 'alice')
    const agents = (await admin.call('GET', '/agents')).items
    gen = agents.find((a) => a.name === '通用助手')
    calc = agents.find((a) => a.name === '计算助手')
    teamA = gen.team_id
    teamB = (await admin.call('GET', '/teams/options')).find((t) => t.id !== teamA).id
    const roles = await admin.call('GET', '/roles')
    const dev = await admin.call('POST', '/users', { username: 'dave', display_name: 'dave', password: PW, role_ids: [roles.find((r) => r.code === 'agent_developer').id] })
    await admin.call('PUT', `/teams/${teamA}/members`, { user_id: dev.id, member_role: 'member' })
    await admin.call('PATCH', `/users/${dev.id}`, { must_change_password: false }).catch(() => {})
    await dave.page.goto(`${BASE}/login`)
    await dave.page.getByPlaceholder('账号').fill('dave')
    await dave.page.getByPlaceholder('密码').fill(PW)
    await dave.page.getByRole('button', { name: '登录' }).click()
    await dave.page.waitForURL(/workbench|password/)
    if (dave.page.url().includes('password')) {
      const [a, b, c] = await dave.page.locator('input').all()
      await a.fill(PW); await b.fill(PW + 'x'); await c.fill(PW + 'x')
      await dave.page.getByRole('button', { name: '保存' }).click()
      await dave.page.waitForURL(/login/)
      await dave.page.getByPlaceholder('账号').fill('dave')
      await dave.page.getByPlaceholder('密码').fill(PW + 'x')
      await dave.page.getByRole('button', { name: '登录' }).click()
      await dave.page.waitForURL(/workbench/)
    }
    return `开发者 dave 在一队；一队 ${teamA.slice(0, 8)}，二队 ${teamB.slice(0, 8)}`
  })

  await step('W1', '一站式：新建到发布并启用，不离开工作台（测点击次数）', async () => {
    const m = meter('新建到发布启用（2.3.3 工作台）')
    await p.goto(`${BASE}/agents`)
    m.surface('Agent 列表')
    await m.click(p.getByRole('button', { name: '新建 Agent' }))
    m.surface('新建弹窗')
    const d = p.getByRole('dialog', { name: '新建 Agent' })
    await m.fill(d.locator('.el-form-item', { hasText: '名称' }).first().locator('input'), '工作台助手')
    await m.fill(d.locator('.el-form-item', { hasText: '编码' }).first().locator('input'), 'wb-helper')
    await d.locator('.el-form-item', { hasText: '模型' }).locator('.el-select__selected-item:not(.is-hidden)').filter({ hasText: 'DeepSeek 主力' }).waitFor()
    await m.click(d.getByRole('button', { name: '创建并进入工作台' }))
    await p.waitForURL(/\/agents\/[0-9a-f-]{36}/)
    m.surface('Agent 工作台')
    wb = p.url().split('/agents/')[1].split('?')[0]
    await m.fill(left().locator('textarea').first(), '你是一个会用工具的计算助手。')
    await m.click(left().locator('.el-checkbox', { hasText: '/ add' }))
    await shot(p, '01-overview')
    await m.click(p.getByRole('button', { name: '保存并发布…' }))
    m.surface('发布弹窗（同一页面上）')
    const pd = p.getByRole('dialog', { name: '发布 工作台助手' })
    await pd.getByText('发布后同时启用').waitFor()
    await shot(p, '02-publish-enable')
    await m.click(pd.getByText('发布后同时启用'))
    await m.click(pd.getByRole('button', { name: '发布并启用' }))
    await p.getByText('已发布 v1 并启用').waitFor()
    const a = await admin.call('GET', `/agents/${wb}`)
    assert(a.status === 'enabled' && a.current_version_no === 1, `应已发布并启用，实际 ${a.status} v${a.current_version_no}`)
    assert(p.url().includes(`/agents/${wb}`), '整个过程没有离开工作台')
    const usable = await alice.call('GET', '/agents/usable')
    assert(usable.some((x) => x.id === wb), '普通用户马上能用')
    return m.done()
  })

  await step('W2', '改提示词后在同一页面重新调试：“保存并发送”（测点击次数）', async () => {
    const m = meter('改提示词到重新调试（2.3.3 工作台）')
    await openWorkbench(p, wb)
    m.surface('Agent 工作台')
    await right().locator('footer textarea').waitFor()
    const before = (await admin.call('GET', `/agents/${wb}`)).revision
    await m.fill(left().locator('textarea').first(), '你是一个会用工具的计算助手。回答要简短。')
    await p.locator('.debug').getByText('发送时会先保存').waitFor()
    await m.fill(right().locator('footer textarea'), 'add 1 2')
    await m.click(right().getByRole('button', { name: '保存并发送' }))
    await right().locator('article.assistant', { hasText: '工具返回：3' }).waitFor()
    const after = await admin.call('GET', `/agents/${wb}`)
    assert(after.revision === before + 1 && after.system_prompt.includes('回答要简短'), '先保存了草稿')
    await shot(p, '03-debug')
    await right().getByRole('button', { name: '执行详情' }).click()
    const drawer = p.getByRole('dialog', { name: '执行详情' })
    await drawer.getByText(`调试草稿 rev ${after.revision}`).waitFor()
    await drawer.locator('.el-drawer__close-btn').click()
    return `${m.done()}；调试用的是刚保存的 rev ${after.revision}`
  })

  await step('W3', '调试会话恢复，不串用别的 Agent、别的账号', async () => {
    await openWorkbench(p, wb)
    await right().locator('article.user', { hasText: 'add 1 2' }).waitFor()
    await openWorkbench(p, calc.id)
    await right().locator('footer textarea').waitFor()
    await p.waitForTimeout(500)
    assert(!(await right().innerText()).includes('add 1 2'), '换了 Agent 不该看到别的 Agent 的调试记录')
    await openWorkbench(dave.page, wb)
    await dave.page.locator('.right footer textarea').waitFor()
    await dave.page.waitForTimeout(500)
    assert(!(await dave.page.locator('.right').innerText()).includes('add 1 2'), '别的账号看不到我的调试记录')
    return '回到工作台接着上次的调试会话；换 Agent、换账号都是各自的会话'
  })

  await step('W4', '调试版本复用：草稿不变不新增调试版本', async () => {
    await openWorkbench(p, wb)
    const box = right().locator('footer textarea')
    const n0 = testVersions(wb)
    for (const t of ['add 2 3', 'add 3 4']) {
      await right().getByRole('button', { name: '发送' }).waitFor()
      await box.fill(t)
      await box.press('Enter')
      await right().locator('article.assistant', { hasText: `工具返回：${t === 'add 2 3' ? 5 : 7}` }).waitFor()
    }
    const n1 = testVersions(wb)
    assert(n1 === n0, `草稿没变，调试版本数应不变：${n0} → ${n1}`)
    return `再发 2 条，调试版本数 ${n0} → ${n1}`
  })

  await step('W5', '调试 revision 冲突：别人改了草稿，旧页面调试被拒绝', async () => {
    await openWorkbench(p, wb)
    await right().locator('footer textarea').waitFor()
    const p2 = await admin.ctx.newPage()
    await openWorkbench(p2, wb)
    await p2.locator('.left textarea').first().fill('别人改过的提示词')
    await p2.getByRole('button', { name: '保存草稿' }).click()
    await p2.getByText('已保存草稿').first().waitFor()
    await p2.close()
    await right().locator('footer textarea').fill('还在吗')
    await right().locator('footer textarea').press('Enter')
    const box = p.locator('.el-message-box', { hasText: '草稿已经被别人改过或发布过' })
    await box.waitFor()
    await shot(p, '04-debug-conflict')
    await box.getByRole('button', { name: /确定|OK/ }).click()
    assert(await right().locator('footer textarea').inputValue() === '还在吗', '被拒绝时输入还给用户')
    return '调试请求带的 revision 对不上，拒绝，输入保留'
  })

  await step('W6', '资源选择器：开发者看不到无权查看的模型和工具，已授权的直接选', async () => {
    const tools = (await admin.call('GET', '/tools?size=50')).items
    const other = tools.find((t) => t.tool_name !== 'add')
    await admin.call('PATCH', `/tools/${other.id}`, { enabled: true, team_ids: [teamB] })
    const prov = (await admin.call('GET', '/models/providers')).items.find((x) => x.name === 'DeepSeek')
    const secret = await admin.call('POST', '/models/deployments', { provider_id: prov.id, name: '二队专用模型', model_name: 'secret-model', capabilities: ['tools'], scope: 'team', team_ids: [teamB] })
    await admin.call('POST', '/models/routes', { code: 'secret', name: '二队路由', deployment_id: secret.id })
    await openWorkbench(dave.page, gen.id)
    const dp = dave.page
    await dp.locator('.left .el-select').first().click()
    await dp.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: 'DeepSeek 主力' }).waitFor()
    const options = await dp.locator('.el-select-dropdown:visible .el-select-dropdown__item').allInnerTexts()
    assert(options.some((o) => o.includes('DeepSeek 主力')), `开发者应看到本团队的模型，实际：${options}`)
    await dp.keyboard.press('Escape')
    const text = await dp.locator('.wb').innerText()
    assert(!options.join().includes('二队专用模型') && !text.includes('二队专用模型'), '开发者看不到只授权给别的团队的模型')
    assert(!text.includes(other.tool_name), '开发者看不到只授权给别的团队的工具')
    assert(!text.includes('fake-llm'), '开发者看不到接口地址')
    if (SHOTS) await dp.screenshot({ path: `${SHOTS}/workbench-05-developer.png` })
    await openWorkbench(p, gen.id)
    await left().locator('.el-select').first().click()
    const item = p.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: '二队专用模型' })
    await item.waitFor()
    assert((await item.getAttribute('class')).includes('is-disabled'), '管理员看得到，但不能选')
    assert((await item.innerText()).includes('没授权给归属团队'), '写明原因')
    await shot(p, '06-admin-model-picker')
    await p.keyboard.press('Escape')
    await section(p, '工具')
    await left().getByText('需要授权才能用').click()
    await left().getByText('没授权给归属团队，请工具管理员授权').first().waitFor()
    return `开发者的模型下拉：${options.map((o) => o.split('\n')[0]).join('、')}（有本团队的，没有二队专用模型），工具里没有 ${other.tool_name}；管理员看到灰掉的选项和原因`
  })

  await step('W7', 'Agent 级模型参数：Claude 不能设 Temperature；设置的最大输出进入版本和执行追溯', async () => {
    await openWorkbench(p, calc.id)
    await section(p, '模型参数')
    await left().getByText('Claude Runtime 不支持设置 Temperature').waitFor()
    assert(await left().locator('.el-form-item', { hasText: 'Temperature' }).locator('input').isDisabled(), 'Temperature 不能填')
    await openWorkbench(p, wb)
    await section(p, '模型参数')
    await left().getByText('（未验证）').waitFor()
    await left().locator('.el-form-item', { hasText: '最大输出 Token' }).locator('input').fill('500')
    await left().getByText('最大输出 Token').click()
    await shot(p, '07-params')
    await p.getByRole('button', { name: '保存并发布…' }).click()
    const pd = p.getByRole('dialog', { name: '发布 工作台助手' })
    await pd.getByText('模型参数').waitFor()
    await pd.getByRole('button', { name: '发布' }).click()
    await p.getByText(/已发布 v2/).waitFor()
    const c = await alice.call('POST', '/conversations', { agent_id: wb, team_id: teamA })
    const sent = await alice.call('POST', `/conversations/${c.id}/messages`, { content: '你好' })
    const e = await waitRun(alice, sent.execution.id)
    assert(e.status === 'COMPLETED', `执行应完成：${e.status} ${e.error_code}`)
    await p.goto(`${BASE}/executions`)
    await p.locator('tbody tr', { hasText: '工作台助手' }).first().click()
    const drawer = p.getByRole('dialog', { name: '执行详情' })
    await drawer.getByText('最大输出 500（Agent 设置）').waitFor()
    await shot(p, '08-trace')
    return '执行详情：实际发送 最大输出 500（Agent 设置）'
  })

  await step('W8', '输入变量和开场白：用户开始会话先填变量，开场白只显示', async () => {
    await openWorkbench(p, wb)
    await section(p, '输入变量和开场白')
    await left().getByRole('button', { name: '添加变量' }).click()
    await left().getByLabel('变量名').fill('city')
    await left().getByLabel('显示名').fill('城市')
    await left().locator('.var .el-checkbox', { hasText: '必填' }).click()
    await left().getByRole('button', { name: '插入提示词' }).click()
    await left().locator('.el-form-item', { hasText: '开场白' }).locator('textarea').fill('您好，我是工作台助手，请先告诉我城市。')
    await shot(p, '09-variables')
    await p.getByRole('button', { name: '保存并发布…' }).click()
    const pd = p.getByRole('dialog', { name: '发布 工作台助手' })
    await pd.getByRole('button', { name: '发布' }).click()
    await p.getByText(/已发布 v3/).waitFor()
    const a = alice.page
    await a.goto(`${BASE}/workbench`)
    await a.locator('aside .el-select').first().click()
    await a.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: '工作台助手' }).click()
    await a.getByRole('button', { name: '新建会话' }).click()
    await a.getByText('您好，我是工作台助手，请先告诉我城市。').waitFor()
    await a.locator('.vars .el-form-item', { hasText: '城市' }).locator('input').fill('上海')
    if (SHOTS) await alice.page.screenshot({ path: `${SHOTS}/workbench-10-user-variables.png` })
    const box = a.locator('footer textarea')
    await box.fill('你好')
    await box.press('Enter')
    await a.getByText('第 1 轮：你好').last().waitFor()
    await a.getByText('本会话的输入变量：city=上海').waitFor()
    const conv = (await alice.call('GET', '/conversations')).items[0]
    const msgs = await alice.call('GET', `/conversations/${conv.id}/messages`)
    assert(msgs.length === 2 && !msgs.some((x) => x.content.includes('您好，我是工作台助手')), '开场白不是消息，不发给模型')
    return '新会话显示开场白和变量表单；会话固定 city=上海；开场白不产生消息'
  })

  await step('W9', '发布并同时启用：发布成功、启用失败时如实说明', async () => {
    const prov = await admin.call('POST', '/models/providers', { name: '没密钥的供应商', provider_type: 'deepseek', base_url: 'http://fake-llm:9000/v1' })
    const d = await admin.call('POST', '/models/deployments', { provider_id: prov.id, name: '没密钥的模型', model_name: 'deepseek-chat', capabilities: ['tools'], scope: 'team', team_ids: [teamA] })
    const r = await admin.call('POST', '/models/routes', { code: 'nokey', name: '没密钥', deployment_id: d.id })
    const a = await admin.call('POST', '/agents', { code: 'nokey-agent', name: '没密钥助手', team_id: teamA, runtime_type: 'generic', model_route_id: r.id, system_prompt: 'x' })
    await openWorkbench(p, a.id)
    await p.getByRole('button', { name: '发布…' }).click()
    const pd = p.getByRole('dialog', { name: '发布 没密钥助手' })
    await pd.getByText('发布后同时启用').click()
    await pd.getByRole('button', { name: '发布并启用' }).click()
    const box = p.locator('.el-message-box', { hasText: '发布成功，启用失败' })
    await box.waitFor()
    const text = (await box.innerText()).replace(/\s+/g, ' ')
    assert(text.includes('已发布 v1，但启用失败') && text.includes('仍是停用状态'), text)
    await shot(p, '11-publish-ok-enable-failed')
    await box.getByRole('button', { name: /确定|OK/ }).click()
    const after = await admin.call('GET', `/agents/${a.id}`)
    assert(after.status === 'disabled' && after.current_version_no === 1, `应是已发布、停用：${after.status}`)
    return text.slice(0, 90)
  })

  await step('W10', '复制：不复制共享团队；目标团队不能用的模型不悄悄换', async () => {
    await openWorkbench(p, gen.id)
    await p.getByRole('button', { name: '更多' }).click()
    await p.getByText('复制成新 Agent').click()
    const d = p.getByRole('dialog', { name: '复制 通用助手' })
    await d.locator('.el-form-item', { hasText: '归属团队' }).locator('.el-select').click()
    await p.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: '勘察二队' }).click()
    await d.getByRole('button', { name: '复制' }).click()
    await d.getByText('不会自动换成别的模型').waitFor()
    await shot(p, '12-copy-blocked')
    assert(await d.getByRole('button', { name: '确认复制' }).isDisabled(), '模型不能用时不能复制，要明确选一个')
    await d.locator('.el-form-item', { hasText: '归属团队' }).locator('.el-select').click()
    await p.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: '勘察一队' }).click()
    await d.getByRole('button', { name: '复制' }).click()
    await p.waitForURL((u) => !u.pathname.endsWith(gen.id))
    const copy = await admin.call('GET', `/agents/${p.url().split('/agents/')[1].split('?')[0]}`)
    assert(copy.status === 'draft' && copy.grant_team_ids.length === 0 && copy.revision === 0, '新草稿，不带共享团队')
    return `到二队：提示模型不能用、不能确认；到一队：直接生成新草稿 ${copy.code}，没有共享团队`
  })

  await step('W11', '恢复历史版本前先处理未保存的修改', async () => {
    await openWorkbench(p, wb, 'versions')
    await left().locator('textarea').first().fill('还没保存的修改')
    const v1 = p.locator('.right .el-collapse-item').filter({ has: p.locator('.el-collapse-item__header b', { hasText: /^v1$/ }) })
    await v1.locator('.el-collapse-item__header').click()
    await v1.getByRole('button', { name: '恢复为草稿' }).click()
    const box = p.locator('.el-message-box', { hasText: '有未保存的修改' })
    await box.waitFor()
    await box.getByRole('button', { name: '取消' }).click()
    assert(await left().locator('textarea').first().inputValue() === '还没保存的修改', '取消后修改还在')
    await v1.getByRole('button', { name: '恢复为草稿' }).click()
    await p.locator('.el-message-box').getByRole('button', { name: '放弃修改，继续恢复' }).click()
    const dlg = p.locator('.el-dialog', { hasText: '把 v1 恢复为草稿' })
    await dlg.getByRole('button', { name: '确认恢复' }).click()
    await p.getByText('已把 v1 的内容恢复成草稿').waitFor()
    const a = await admin.call('GET', `/agents/${wb}`)
    assert(a.system_prompt === '你是一个会用工具的计算助手。' && a.current_version_no === 3, '只改了草稿，线上版本没变')
    return '有未保存修改时先问；放弃后才恢复；线上仍是 v3'
  })

  await step('W12', '收回模型授权前提示会影响哪些 Agent（不拦紧急撤权）', async () => {
    await p.goto(`${BASE}/models`)
    await p.locator('.el-tab-pane:visible tr', { hasText: 'DeepSeek 主力' }).first().getByRole('button', { name: '编辑' }).click()
    const d = p.getByRole('dialog', { name: '编辑模型' })
    await d.locator('.el-form-item', { hasText: '团队' }).last().locator('.el-tag__close').first().click()
    await d.getByRole('button', { name: '保存' }).click()
    const box = p.locator('.el-message-box', { hasText: '收回授权会影响正在用这个模型的 Agent' })
    await box.waitFor()
    const text = (await box.innerText()).replace(/\s+/g, ' ')
    assert(text.includes('通用助手') && text.includes('工作台助手'), text)
    await shot(p, '13-revoke-hint')
    await box.getByRole('button', { name: '先不改' }).click()
    const dep = (await admin.call('GET', '/models/deployments')).items.find((x) => x.name === 'DeepSeek 主力')
    assert(dep.team_ids.includes(teamA), '先不改：授权没变')
    return text.slice(0, 80)
  })
} finally {
  await browser.close()
  const pass = results.filter((r) => r.ok).length
  console.log(`\n结果：${pass}/${results.length} 通过${errors.length ? `；页面脚本错误：${errors.join(' | ')}` : '；页面没有脚本错误'}`)
  console.log(JSON.stringify(clicks))
  if (SHOTS) {
    writeFileSync(`${SHOTS}/workbench-results.json`, JSON.stringify({ results, errors }, null, 2))
    writeFileSync(`${SHOTS}/workbench-clicks.json`, JSON.stringify(clicks, null, 2))
  }
  if (pass !== results.length || errors.length) process.exitCode = 1
}
