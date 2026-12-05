// 端到端验收：在真实浏览器里走完 V0.1 的验收场景。
// 需要先用演示配置启动整套服务，且数据库是全新的。
// 用法：ADMIN_PASSWORD=... node e2e/acceptance.mjs [截图目录]
import { chromium } from 'playwright'

const BASE = process.env.BASE_URL ?? 'http://127.0.0.1:8080'
const SHOTS = process.argv[2]
const PW = 'E2e-passw0rd'
const errors = []
const ok = (n, text) => console.log(`✓ ${n}. ${text}`)
const assert = (c, m) => { if (!c) throw new Error(m) }

const browser = await chromium.launch()
async function newUser() {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
  const page = await ctx.newPage()
  page.setDefaultTimeout(15000)
  page.on('console', (m) => m.type() === 'error' && !/401|404|403/.test(m.text()) && errors.push(m.text()))
  page.on('pageerror', (e) => errors.push(String(e)))
  const call = async (method, path, data, expect = 200) => {
    const r = await ctx.request.fetch(`${BASE}/api/v1${path}`, { method, data, headers: { 'X-Requested-With': 'aap' } })
    const body = await r.json()
    assert(r.status() === expect, `${method} ${path} 期望 ${expect} 实际 ${r.status()} ${JSON.stringify(body)}`)
    return body.data
  }
  return { page, call }
}
const shot = (page, name) => SHOTS && page.screenshot({ path: `${SHOTS}/${name}.png` })
async function login(page, user, pw, change) {
  await page.goto(`${BASE}/login`)
  await page.getByPlaceholder('账号').fill(user)
  await page.getByPlaceholder('密码').fill(pw)
  await page.getByRole('button', { name: '登录' }).click()
  if (!change) return page.waitForURL(/workbench/)
  await page.waitForURL(/password/)
  const [a, b, c] = await page.locator('input').all()
  await a.fill(pw); await b.fill(change); await c.fill(change)
  await page.getByRole('button', { name: '保存' }).click()
  await page.waitForURL(/login/)
  await login(page, user, change)
}
async function choose(page, scope, label, option) {
  await scope.locator('.el-form-item', { hasText: label }).first().locator('.el-select').click()
  await page.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: option }).first().click()
}
const field = (scope, label) => scope.locator('.el-form-item', { hasText: label }).first().locator('input, textarea').first()

try {
  const admin = await newUser()
  const p = admin.page
  await login(p, 'admin', process.env.ADMIN_PASSWORD, PW)
  ok(1, '管理员登录，并被要求修改初始密码')

  await p.goto(`${BASE}/models`)
  for (const [n, type, name, url, model] of [
    [2, 'Anthropic Claude', 'Claude', 'http://fake-llm:9000', 'claude-opus-5-5'],
    [3, 'DeepSeek', 'DeepSeek', 'http://fake-llm:9000/v1', 'deepseek-chat'],
  ]) {
    await p.getByRole('tab', { name: '供应商' }).click()
    await p.getByRole('button', { name: '添加供应商' }).click()
    let d = p.getByRole('dialog', { name: '添加供应商' })
    await choose(p, d, '类型', type)
    await field(d, '名称').fill(name)
    await field(d, '接口地址').fill(url)
    await field(d, 'API Key').fill('sk-demo-key-000000001')
    await d.getByRole('button', { name: '保存' }).click()
    await d.waitFor({ state: 'hidden' })
    await p.getByRole('tab', { name: '模型', exact: true }).click()
    await p.getByRole('button', { name: '添加模型' }).click()
    d = p.getByRole('dialog', { name: '添加模型' })
    await d.locator('.el-select').first().click()
    await p.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: name }).first().click()
    await field(d, '显示名称').fill(`${name} 主力`)
    await field(d, '模型名称').fill(model)
    await d.getByRole('button', { name: '保存' }).click()
    await d.waitFor({ state: 'hidden' })
    ok(n, `创建 ${name} 模型配置`)
  }
  for (const name of ['Claude', 'DeepSeek']) {
    await p.locator('tr', { hasText: `${name} 主力` }).getByRole('button', { name: '测试连接' }).click()
    await p.locator('tr', { hasText: `${name} 主力` }).getByText('正常').waitFor()
  }
  await shot(p, '01-models')
  ok(4, '两个模型的连接测试都成功')

  const deps = (await admin.call('GET', '/models/deployments')).items
  for (const d of deps) await admin.call('POST', '/models/routes', { code: d.provider_type, name: d.name, deployment_id: d.id })
  const teamA = await admin.call('POST', '/teams', { name: '勘察一队', code: 'team-a' })
  const teamB = await admin.call('POST', '/teams', { name: '勘察二队', code: 'team-b' })
  // 新模型默认没有授权，要明确授权给一队
  await p.reload()
  await p.getByRole('cell', { name: '未授权' }).nth(1).waitFor()
  for (const x of deps) await admin.call('PATCH', `/models/deployments/${x.id}`, { scope: 'team', team_ids: [teamA.id] })
  const roles = await admin.call('GET', '/roles')
  const member = roles.find((r) => r.code === 'member').id
  for (const [u, t] of [['alice', teamA], ['bob', teamB]]) {
    const x = await admin.call('POST', '/users', { username: u, display_name: u, password: 'Init-passw0rd', role_ids: [member] })
    await admin.call('PUT', `/teams/${t.id}/members`, { user_id: x.id, member_role: 'member' })
  }

  await p.goto(`${BASE}/tools`)
  await p.getByRole('button', { name: '新增 MCP 服务' }).click()
  let d = p.getByRole('dialog', { name: '新增 MCP 服务' })
  await field(d, '编码').fill('demo')
  await field(d, '名称').fill('示例工具')
  await field(d, '地址').fill('http://demo-mcp:9100/mcp')
  await choose(p, d, '认证', 'Bearer Token')
  await field(d, '密钥').fill('demo-token-for-local-only')
  await d.getByRole('button', { name: '保存' }).click()
  await d.waitFor({ state: 'hidden' })
  await p.getByRole('button', { name: '获取工具' }).click()
  await p.getByText('新增 5').waitFor()
  await p.getByRole('tab', { name: '工具', exact: true }).click()
  await p.locator('tr', { hasText: '两个整数相加' }).click()
  d = p.getByRole('dialog', { name: 'add' })
  await d.locator('.el-switch').click()
  await d.locator('.el-select').click()
  await p.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: '勘察一队' }).click()
  await d.getByText('两个整数相加').click() // 收起下拉框
  await shot(p, '02-tool')
  await d.getByRole('button', { name: '保存' }).click()
  await p.getByText('已保存，立即生效').waitFor()

  // 2.3.3 起：新建只填最少几项（含模型），然后在 Agent 工作台里写提示词、选工具、保存
  for (const [rt, name, code] of [['Claude Runtime', '计算助手', 'calc-claude'], ['Generic Runtime（其他模型）', '通用助手', 'calc-generic']]) {
    await p.goto(`${BASE}/agents`)
    await p.getByRole('button', { name: '新建 Agent' }).click()
    d = p.getByRole('dialog', { name: '新建 Agent' })
    await field(d, '名称').fill(name)
    await field(d, '编码').fill(code)
    await choose(p, d, '归属团队', '勘察一队')
    await d.getByText(rt, { exact: true }).click()
    // 等换完运行时、新的模型列表回来，选中的是这个运行时的模型
    await d.locator('.el-form-item', { hasText: '模型' }).locator('.el-select__selected-item:not(.is-hidden)').filter({ hasText: rt === 'Claude Runtime' ? 'Claude 主力' : 'DeepSeek 主力' }).waitFor()
    await d.getByRole('button', { name: '创建并进入工作台' }).click()
    await p.waitForURL(/\/agents\/[0-9a-f-]{36}/)
    await p.locator('.left textarea').first().fill('你是一个会用工具的计算助手。')
    await p.locator('.left .el-checkbox', { hasText: '/ add' }).click()
    if (code === 'calc-claude') await shot(p, '03-agent-form')
    await p.getByRole('button', { name: '保存草稿' }).click()
    await p.getByText('已保存草稿').first().waitFor()
  }
  await p.goto(`${BASE}/agents`)
  ok(5, '创建 Agent')
  ok(6, '绑定模型和 MCP 工具')
  for (const name of ['计算助手', '通用助手']) {
    const row = p.locator('tr', { hasText: name })
    await row.getByRole('button', { name: '发布' }).click()
    // 发布前先检查，通过后才有“发布”按钮
    d = p.getByRole('dialog', { name: `发布 ${name}` })
    await d.getByText('检查通过').or(d.locator('.el-alert--warning').first()).waitFor()
    await d.getByRole('button', { name: '发布' }).click()
    // 第一次发布后是停用的，要手动启用
    const done = p.getByRole('dialog', { name: '发布成功' })
    await done.getByText('第一次发布后是停用的').waitFor()
    await done.getByRole('button', { name: '确定' }).click()
    await row.getByText('v1').waitFor()
    await row.getByRole('button', { name: '启用' }).click()
    await p.getByRole('dialog', { name: '请确认' }).getByRole('button', { name: '确定' }).click()
    await row.getByRole('button', { name: '停用' }).waitFor()
  }
  await shot(p, '04-agents')
  ok(7, '发布 Agent')

  const alice = await newUser()
  const a = alice.page
  await login(a, 'alice', 'Init-passw0rd', PW)
  ok(8, '普通用户登录')
  await a.getByText('已发布').count()
  assert((await a.locator('nav .item', { hasText: '模型中心' }).count()) === 0, '普通用户不该看到管理菜单')
  let convId = ''
  for (const name of ['计算助手', '通用助手']) {
    await a.locator('aside .el-select').first().click()
    await a.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: name }).click()
    await a.getByRole('button', { name: '新建会话' }).click()
    const box = a.locator('footer textarea')
    await box.fill('你好，请介绍自己')
    await box.press('Enter')
    await a.getByText('第 1 轮：你好，请介绍自己').last().waitFor()
    await a.getByRole('button', { name: '发送' }).waitFor()
    await box.fill('add 20 22')
    await box.press('Enter')
    await a.locator('article.assistant', { hasText: '工具返回：42' }).waitFor()
    await a.locator('aside .steps', { hasText: 'add' }).getByText('成功').waitFor()
    await a.getByRole('button', { name: '发送' }).waitFor()
    await shot(a, `05-chat-${name === '计算助手' ? 'claude' : 'generic'}`)
    await box.fill('再说一句')
    await box.press('Enter')
    await a.getByText('第 3 轮：再说一句').last().waitFor()
    await a.getByRole('button', { name: '发送' }).waitFor()
  }
  ok(9, '创建会话')
  ok(10, '两种运行时都能多轮对话')
  ok(11, '两种运行时都成功调用 MCP 工具')

  const box = a.locator('footer textarea')
  await box.fill('slow 测试停止')
  await box.press('Enter')
  await a.locator('article.assistant[aria-live]', { hasText: '慢慢慢' }).waitFor()
  const len1 = (await a.locator('article.assistant[aria-live]').innerText()).length
  await a.waitForTimeout(800)
  const len2 = (await a.locator('article.assistant[aria-live]').innerText()).length
  assert(len2 > len1, '内容应该一点点出现')
  await shot(a, '06-streaming')
  await a.getByRole('button', { name: '停止' }).click()
  await a.getByText('执行已停止').waitFor()
  await shot(a, '07-stopped')
  ok(12, '流式输出、工具状态、停止都正常')
  await a.reload()
  await a.locator('aside .list .row').first().waitFor()
  convId = (await alice.call('GET', '/conversations')).items[0].id

  await p.goto(`${BASE}/executions`)
  await p.locator('tbody tr').nth(6).waitFor()
  await p.locator('tbody tr', { hasText: '计算助手' }).nth(1).click()
  d = p.getByRole('dialog', { name: '执行详情' })
  await d.getByText('工具调用 (1)').waitFor()
  await d.locator('.el-collapse-item__header').first().click()
  await p.waitForTimeout(500)
  await shot(p, '08-execution')
  ok(13, '执行过程完整记录')
  await p.goto(`${BASE}/models`)
  await p.getByRole('tab', { name: '用量统计' }).click()
  await p.locator('.chart canvas').waitFor()
  await p.getByRole('cell', { name: 'DeepSeek 主力' }).waitFor()
  await p.waitForTimeout(900)
  await shot(p, '09-usage')
  ok(14, '管理员能看模型调用和 Token')

  const bob = await newUser()
  await login(bob.page, 'bob', 'Init-passw0rd', PW)
  await bob.page.getByText('还没有可用的 Agent').waitFor()
  await bob.call('GET', `/conversations/${convId}/messages`, undefined, 404)
  const agents = (await admin.call('GET', '/agents')).items
  await bob.call('POST', '/conversations', { agent_id: agents[0].id, team_id: teamA.id }, 404)
  await bob.call('GET', '/models/providers', undefined, 403)
  ok(15, '二队的人看不到一队的 Agent 和会话')

  await p.goto(`${BASE}/system`)
  await p.getByRole('tab', { name: '审计日志' }).click()
  await p.getByText('agent.publish').first().waitFor()
  await shot(p, '10-audit')
  await a.locator('nav button', { hasText: '深色' }).click()
  await a.locator('aside .list .row .open').first().click()
  await a.waitForTimeout(700)
  await shot(a, '11-dark')
  assert(errors.length === 0, '浏览器有报错：' + errors.join('\n'))
  ok(16, 'Docker Compose 部署可用，浏览器没有报错')
} catch (e) {
  console.error('✗ 失败：', e.message, errors.slice(0, 3))
  if (SHOTS) for (const c of browser.contexts()) for (const x of c.pages()) await x.screenshot({ path: `${SHOTS}/fail-${Date.now()}.png` })
  process.exitCode = 1
} finally {
  await browser.close()
}
