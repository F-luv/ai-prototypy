// 2.3.2 版本与配置治理的浏览器专项验收：17 项加 1 个准备步骤、1 项模拟升级前执行，共 19 项。
// 不要直接运行，用 `scripts/acceptance.sh --governance`：它建一套独立的临时环境，先跑 acceptance.mjs 准备数据，
// 再跑本脚本，最后删掉整套临时环境。本脚本依赖 acceptance.mjs 留下的数据（admin、alice 的密码已改成 E2e-passw0rd，
// 有“DeepSeek 主力”模型和同名路由，“通用助手”v1 已启用）。
// 管理员的操作都走页面；普通用户用接口发消息，再读回执行记录，看实际用了哪个版本和模型。
// 只用合成数据、假模型（fake-llm）和假密钥。第 17b 项会直接改临时数据库：改之前核对目标容器确实是这次运行创建的
// 临时项目的数据库（项目标签、服务名、项目目录、创建时间），任何一项对不上就拒绝。
import { execFileSync } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const BASE = process.env.BASE_URL
const PROJECT = process.env.E2E_COMPOSE_PROJECT ?? ''
const DB = process.env.E2E_DB_CONTAINER ?? ''
const STARTED = Number(process.env.E2E_STARTED)
if (!BASE || !/^aap-e2e(-|$)/.test(PROJECT) || !/^[0-9a-f]{12,64}$/.test(DB) || !STARTED) {
  console.error('请用 scripts/acceptance.sh --governance 运行（需要 BASE_URL、临时项目名、这次创建的数据库容器编号和开始时间）')
  process.exit(2)
}
/** 直接写库前核对目标：必须是这次运行创建的、这个临时项目的 postgres 服务，项目目录就是当前仓库。 */
function verifyDb() {
  const out = execFileSync('docker', ['inspect', '-f',
    '{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}|{{index .Config.Labels "com.docker.compose.project.working_dir"}}|{{.Created}}', DB]).toString().trim()
  const [project, service, dir, created] = out.split('|')
  const fresh = Date.parse(created) / 1000 >= STARTED - 5
  if (project !== PROJECT || service !== 'postgres' || dir !== process.cwd() || !fresh) {
    throw new Error(`目标数据库容器不是这次运行创建的临时数据库，拒绝写入：${out}`)
  }
}
try {
  verifyDb() // 开始前先核对一次，写库前再核对一次
} catch (e) {
  console.error(e.message)
  process.exit(2)
}
const SHOTS = process.argv[2]
const PW = 'E2e-passw0rd'
const ACTIVE = ['PENDING', 'QUEUED', 'RUNNING', 'WAITING_APPROVAL']
const results = []
const errors = []
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const assert = (c, m) => { if (!c) throw new Error(m) }
const browser = await chromium.launch()

async function newUser() {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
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
const field = (scope, label) => scope.locator('.el-form-item', { hasText: label }).first().locator('input, textarea').first()
async function choose(page, scope, label, option) {
  await scope.locator('.el-form-item', { hasText: label }).first().locator('.el-select').click()
  await page.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: option }).first().click()
}
const shot = (page, name) => SHOTS && page.screenshot({ path: `${SHOTS}/governance-${name}.png` })
async function step(id, name, fn) {
  try {
    const note = await fn()
    results.push({ id, name, ok: true, note: note ?? '' })
    console.log(`✓ ${id} ${name}${note ? `：${note}` : ''}`)
  } catch (e) {
    results.push({ id, name, ok: false, note: e.message })
    console.log(`✗ ${id} ${name}：${e.message}`)
    if (SHOTS) for (const [j, c] of browser.contexts().entries()) for (const [i, x] of c.pages().entries()) await x.screenshot({ path: `${SHOTS}/governance-fail-${id}-${j}${i}.png` }).catch(() => {})
  }
}

const admin = await newUser()
const p = admin.page
const alice = await newUser()
let gen, conv, spare, main, lastId

/** 普通用户发一条消息，等执行结束，返回执行记录；被拒绝时返回错误。 */
async function ask(text) {
  const r = await alice.req('POST', `/conversations/${conv.id}/messages`, { content: text })
  if (r.status !== 200) return { refused: true, status: r.status, code: r.body.code, message: r.body.message }
  let e = r.data.execution
  lastId = e.id
  for (let i = 0; i < 60 && ACTIVE.includes(e.status); i++) {
    await sleep(500)
    e = await alice.call('GET', `/executions/${e.id}`)
  }
  return e
}
const ran = (e) => `${e.status} v${e.agent_version_no} ${e.model_name}`
async function expectRun(text, version, model) {
  const e = await ask(text)
  assert(!e.refused, `应该能执行，实际被拒绝 ${e.code} ${e.message}`)
  assert(e.status === 'COMPLETED' && e.agent_version_no === version && e.model_name === model, `期望 COMPLETED v${version} ${model}，实际 ${ran(e)} ${e.error_code ?? ''}`)
  return e
}
async function expectRefused(text, code) {
  const e = await ask(text)
  if (e.refused) {
    assert(!code || e.code === code, `期望拒绝码 ${code}，实际 ${e.code} ${e.message}`)
    return `${e.code}：${e.message}`
  }
  assert(e.status === 'FAILED' && (!code || e.error_code === code), `应该被拒绝，实际 ${ran(e)} ${e.error_code ?? ''}`)
  return `执行失败 ${e.error_code}：${e.error_message}`
}
/** 版本抽屉里第 n 版那一项（按标题里的版本号精确匹配，v1 不会匹配到 v12 或说明文字） */
const ver = (dr, n) => dr.locator('.el-collapse-item').filter({ has: p.locator('.el-collapse-item__header b', { hasText: new RegExp(`^v${n}$`) }) })
/** 模型中心当前可见的标签页：切换标签后，之前的表格仍隐藏在页面里，不限定会点到隐藏行 */
const pane = () => p.locator('.el-tab-pane:visible')
const genRow = () => p.locator('tr', { hasText: '通用助手' })
async function gotoAgents() {
  await p.goto(`${BASE}/agents`)
  await genRow().first().waitFor()
}
async function gotoModels(tab) {
  await p.goto(`${BASE}/models`)
  await p.getByRole('tab', { name: tab, exact: true }).click()
}
async function closeAlert(text) {
  const box = p.locator('.el-message-box', { hasText: '没有完成' })
  await box.waitFor()
  const body = await box.innerText()
  assert(body.includes(text), `提示应包含“${text}”，实际：${body}`)
  await box.getByRole('button', { name: /确定|OK/ }).click()
  await box.waitFor({ state: 'hidden' })
  return body.replace(/\s+/g, ' ').replace('没有完成', '').replace(/确定|OK/, '').trim()
}
async function editRoute(fn) {
  await gotoModels('路由')
  await pane().locator('tr', { hasText: 'DeepSeek 主力' }).first().getByRole('button', { name: '编辑' }).click()
  const d = p.getByRole('dialog', { name: '编辑路由' })
  await fn(d)
  await d.getByRole('button', { name: '保存' }).click()
  await d.waitFor({ state: 'hidden' })
}
async function publishUi(expectNo) {
  await gotoAgents()
  await genRow().getByRole('button', { name: '发布' }).click()
  const d = p.getByRole('dialog', { name: '发布 通用助手' })
  await d.getByText('检查通过').or(d.locator('.el-alert--warning').first()).or(d.locator('.el-alert--error').first()).waitFor()
  if (expectNo) {
    await d.getByRole('button', { name: '发布' }).click()
    await p.getByText(`已发布 v${expectNo}`).waitFor()
    await genRow().getByText(`v${expectNo}`).waitFor()
  }
  return d
}
async function openDeployment(name) {
  await gotoModels('模型')
  await p.locator('tr', { hasText: name }).first().getByRole('button', { name: '编辑' }).click()
  return p.getByRole('dialog', { name: '编辑模型' })
}
async function patchDeployment(id, body) {
  let r = await admin.req('PATCH', `/models/deployments/${id}`, body)
  if (r.body.code === 'MODEL_CHANGE_NEEDS_CONFIRM') r = await admin.req('PATCH', `/models/deployments/${id}`, { ...body, confirm_token: r.body.details.token })
  assert(r.status === 200, `改模型失败 ${r.status} ${JSON.stringify(r.body)}`)
}
const noBox = async () => { await p.waitForTimeout(800); assert(!(await p.locator('.el-message-box').isVisible()), '不该弹出影响确认') }

try {
  await step('准备', '登录、建备用模型、普通用户开会话、基线执行', async () => {
    await login(p, 'admin')
    await login(alice.page, 'alice')
    gen = (await admin.call('GET', '/agents')).items.find((a) => a.name === '通用助手')
    const deps = (await admin.call('GET', '/models/deployments')).items
    main = deps.find((d) => d.name === 'DeepSeek 主力')
    spare = await admin.call('POST', '/models/deployments', {
      provider_id: main.provider_id, name: 'DeepSeek 备用', model_name: 'deepseek-backup', model_type: 'chat',
      capabilities: ['tools', 'streaming'], scope: 'team', team_ids: [gen.team_id],
    })
    assert((await admin.call('POST', `/models/deployments/${spare.id}/test`)).ok, '备用模型连接测试失败')
    conv = await alice.call('POST', '/conversations', { agent_id: gen.id, team_id: gen.team_id })
    return ran(await expectRun('基线', 1, 'DeepSeek 主力'))
  })

  await step(1, '路由切换后已发布版本仍使用原模型', async () => {
    await editRoute((d) => choose(p, d, '指向模型', 'DeepSeek 备用'))
    await pane().locator('tr', { hasText: 'DeepSeek 主力' }).getByText('DeepSeek 备用').waitFor()
    await shot(p, '01-route-switched')
    return `路由已指向备用；执行：${ran(await expectRun('切换路由后', 1, 'DeepSeek 主力'))}`
  })

  await step(2, '停用路由后已发布版本继续运行', async () => {
    await editRoute((d) => d.locator('.el-switch').click())
    await pane().locator('tr', { hasText: 'DeepSeek 主力' }).getByText('停用').waitFor()
    return `执行：${ran(await expectRun('停用路由后', 1, 'DeepSeek 主力'))}`
  })

  await step(3, '停用路由后草稿调试和新发布被拒绝', async () => {
    // 2.3.3 起调试在 Agent 工作台右侧
    await gotoAgents()
    await genRow().getByRole('button', { name: '测试' }).click()
    const drawer = p.locator('.right')
    const box = drawer.locator('footer textarea')
    await box.fill('调试一下')
    await box.press('Enter')
    const msg = p.locator('.el-message--error, .el-message-box').first()
    await msg.waitFor()
    const debugText = (await msg.innerText()).replace(/\s+/g, ' ')
    assert(/停用/.test(debugText), `调试应提示停用，实际：${debugText}`)
    await shot(p, '03-debug-refused')
    await p.keyboard.press('Escape')
    const d = await publishUi()
    const err = d.locator('.el-alert--error').first()
    await err.waitFor()
    const pubText = await err.innerText()
    assert((await d.getByRole('button', { name: '发布' }).count()) === 0, '检查不通过时不该有发布按钮')
    const api = await admin.req('POST', `/agents/${gen.id}/publish`, { release_note: '', expected_revision: (await admin.call('GET', `/agents/${gen.id}`)).revision })
    assert(api.status >= 400, '绕过页面直接发布也应被拒绝')
    await shot(p, '03-publish-refused')
    await d.getByRole('button', { name: '关闭', exact: true }).click()
    return `调试：${debugText}；发布检查：${pubText}；直接调接口 ${api.status} ${api.body.code}`
  })

  await step(4, '草稿与线上版本隔离', async () => {
    await editRoute((d) => d.locator('.el-switch').click()) // 重新启用路由（仍指向备用），后面发布要用
    await gotoAgents()
    await genRow().getByRole('button', { name: '编辑' }).click()
    await p.locator('.left textarea').first().fill('草稿里的新提示词')
    await p.getByRole('button', { name: '保存草稿' }).click()
    await p.getByText('已保存草稿').first().waitFor()
    await gotoAgents()
    await genRow().getByText('有未发布的修改').waitFor()
    const e = await expectRun('草稿改了以后', 1, 'DeepSeek 主力')
    const v1 = (await admin.call('GET', `/agents/${gen.id}/versions`)).find((v) => v.version_no === 1)
    assert(v1.system_prompt === '你是一个会用工具的计算助手。', 'v1 的提示词被改了')
    return `列表显示“有未发布的修改”；执行仍是 ${ran(e)}；v1 提示词未变`
  })

  await step(7, '两个浏览器页面并发编辑冲突保护', async () => {
    const p2 = await admin.ctx.newPage()
    await gotoAgents()
    await p2.goto(`${BASE}/agents`)
    // 2.3.3 起编辑在 Agent 工作台里；冲突提示在页面顶部，输入保留
    await genRow().getByRole('button', { name: '编辑' }).click()
    await p2.locator('tr', { hasText: '通用助手' }).getByRole('button', { name: '编辑' }).click()
    await p.locator('.left textarea').first().fill('A 页面的修改')
    await p2.locator('.left textarea').first().fill('B 页面的修改')
    await p.getByRole('button', { name: '保存草稿' }).click()
    await p.getByText('已保存草稿').first().waitFor()
    await p2.getByRole('button', { name: '保存草稿' }).click()
    const alert = p2.locator('.el-alert', { hasText: '草稿已经被别人改过' })
    await alert.waitFor()
    const text = (await alert.innerText()).replace(/\s+/g, ' ')
    await shot(p2, '07-conflict')
    assert(await p2.locator('.left textarea').first().inputValue() === 'B 页面的修改', 'B 页面的输入应保留')
    const now = await admin.call('GET', `/agents/${gen.id}`)
    assert(now.system_prompt === 'A 页面的修改', `草稿应是 A 的内容，实际：${now.system_prompt}`)
    await p2.close()
    return `B 页面提示“${text.slice(0, 60)}”，输入保留，草稿是 A 的内容`
  })

  await step(5, '新版本发布及历史版本不可变', async () => {
    await publishUi(2)
    await genRow().getByRole('button', { name: 'v2' }).click()
    const dr = p.locator('.el-drawer', { hasText: '版本记录：通用助手' })
    const v1 = ver(dr, 1)
    const v2 = ver(dr, 2)
    await v1.locator('.el-collapse-item__header').click()
    await v2.locator('.el-collapse-item__header').click()
    await v1.getByText('DeepSeek 主力（deepseek-chat）').waitFor()
    await v1.getByText('你是一个会用工具的计算助手。').waitFor()
    await v2.getByText('DeepSeek 备用（deepseek-backup）').waitFor()
    await v2.getByText('A 页面的修改').waitFor()
    await v1.getByText('发布时锁定').waitFor()
    await shot(p, '05-versions')
    await p.keyboard.press('Escape')
    const e = await expectRun('发布 v2 以后', 2, 'DeepSeek 备用')
    return `v1 仍是主力和原提示词，v2 是备用和新提示词；执行 ${ran(e)}`
  })

  await step(6, '无改动重复发布保护', async () => {
    const d = await publishUi()
    const pub = d.getByRole('button', { name: '发布' })
    let text
    if (await pub.count()) {
      await pub.click()
      text = await closeAlert('没有要发布的修改')
    } else {
      text = await d.locator('.el-alert--error').first().innerText()
      assert(text.includes('没有要发布的修改'), `检查应提示没有修改，实际：${text}`)
    }
    await shot(p, '06-nothing-to-publish')
    if (await d.isVisible()) await p.keyboard.press('Escape')
    const n = (await admin.call('GET', `/agents/${gen.id}/versions`)).length
    assert(n === 2, `版本数应还是 2，实际 ${n}`)
    return `提示“${text}”，版本数仍是 2`
  })

  await step(8, '版本详情及差异比较', async () => {
    await gotoAgents()
    await genRow().getByRole('button', { name: 'v2' }).click()
    const dr = p.locator('.el-drawer', { hasText: '版本记录：通用助手' })
    await dr.getByRole('button', { name: '草稿和线上版本比较' }).click()
    let dlg = p.locator('.el-dialog', { hasText: '比较：' })
    await dlg.getByText('没有不同。').waitFor()
    await dlg.locator('.el-dialog__headerbtn').click()
    await dlg.waitFor({ state: 'hidden' })
    const v1 = ver(dr, 1)
    await v1.locator('.el-collapse-item__header').click()
    await v1.getByRole('button', { name: '和草稿比较' }).click()
    dlg = p.locator('.el-dialog', { hasText: '比较：' })
    await dlg.getByText('你是一个会用工具的计算助手。').waitFor()
    await dlg.getByText('A 页面的修改').waitFor()
    const text = (await dlg.innerText()).replace(/\s+/g, ' ')
    assert(text.includes('DeepSeek 主力') && text.includes('DeepSeek 备用'), `差异里应有模型变化，实际：${text}`)
    await shot(p, '08-diff')
    await dlg.locator('.el-dialog__headerbtn').click()
    await p.keyboard.press('Escape')
    return `草稿=线上显示“没有不同”；v1 对草稿列出：${text.slice(0, 160)}`
  })

  await step(9, '恢复预览及过期保护', async () => {
    await gotoAgents()
    await genRow().getByRole('button', { name: 'v2' }).click()
    const dr = p.locator('.el-drawer', { hasText: '版本记录：通用助手' })
    const v1 = ver(dr, 1)
    await v1.locator('.el-collapse-item__header').click()
    await v1.getByRole('button', { name: '恢复为草稿' }).click()
    const dlg = p.locator('.el-dialog', { hasText: '把 v1 恢复为草稿' })
    await dlg.locator('tbody tr').first().waitFor()
    const before = (await dlg.locator('tbody').innerText()).replace(/\s+/g, ' ')
    await shot(p, '09-restore-preview')
    // 预览打开期间，另一处收回了一队对“备用”的授权（路由现在指向备用，恢复后的草稿要用它）
    await patchDeployment(spare.id, { scope: 'team', team_ids: [] })
    await dlg.getByRole('button', { name: '确认恢复' }).click()
    const text = await closeAlert('预览之后情况有变化')
    const draft = await admin.call('GET', `/agents/${gen.id}`)
    assert(draft.system_prompt === 'A 页面的修改', '过期预览不该改动草稿')
    await dlg.getByRole('button', { name: '取消' }).click()
    await p.keyboard.press('Escape')
    await patchDeployment(spare.id, { scope: 'team', team_ids: [gen.team_id] }) // 恢复授权，后面的步骤要用
    return `预览项：${before.slice(0, 200)}；收回备用模型授权后确认被拒：“${text}”，草稿没变`
  })

  await step(10, '历史版本恢复只修改草稿', async () => {
    await gotoAgents()
    await genRow().getByRole('button', { name: 'v2' }).click()
    const dr = p.locator('.el-drawer', { hasText: '版本记录：通用助手' })
    const v1 = ver(dr, 1)
    await v1.locator('.el-collapse-item__header').click()
    await v1.getByRole('button', { name: '恢复为草稿' }).click()
    const dlg = p.locator('.el-dialog', { hasText: '把 v1 恢复为草稿' })
    await dlg.locator('tbody tr').first().waitFor()
    const items = (await dlg.locator('tbody').innerText()).replace(/\s+/g, ' ')
    await dlg.getByRole('button', { name: '确认恢复' }).click()
    await p.getByText('已把 v1 的内容恢复成草稿').waitFor()
    const a = await admin.call('GET', `/agents/${gen.id}`)
    assert(a.system_prompt === '你是一个会用工具的计算助手。', `草稿应恢复成 v1 的提示词，实际 ${a.system_prompt}`)
    assert(a.current_version_no === 2 && a.status === 'enabled', `线上版本和状态不该变，实际 v${a.current_version_no} ${a.status}`)
    const e = await expectRun('恢复以后', 2, 'DeepSeek 备用')
    await p.keyboard.press('Escape')
    return `重新预览：${items.slice(0, 160)}；确认后草稿=v1 提示词，线上仍 v2 启用，执行 ${ran(e)}`
  })

  await step(11, '恢复后发布新递增版本', async () => {
    await publishUi(3)
    const vs = await admin.call('GET', `/agents/${gen.id}/versions`)
    const v3 = vs.find((v) => v.version_no === 3)
    assert(vs.length === 3 && v3.system_prompt === '你是一个会用工具的计算助手。', '应生成 v3，内容是恢复的 v1')
    const e = await expectRun('发布 v3 以后', 3, 'DeepSeek 备用')
    return `生成 v3（不是覆盖 v1），执行 ${ran(e)}`
  })

  await step(12, '模型行为变更影响确认', async () => {
    let d = await openDeployment('DeepSeek 备用')
    await field(d, 'Temperature').fill('0.3')
    await d.getByRole('button', { name: '保存' }).click()
    let box = p.locator('.el-message-box', { hasText: '这次修改会影响已发布的 Agent' })
    await box.waitFor()
    const text = (await box.innerText()).replace(/\s+/g, ' ')
    assert(text.includes('通用助手（v3）') && text.includes('马上受影响'), `影响清单应列出通用助手 v3，实际：${text}`)
    await shot(p, '12-impact')
    await box.getByRole('button', { name: '先不改' }).click()
    let dep = (await admin.call('GET', '/models/deployments')).items.find((x) => x.id === spare.id)
    assert(dep.temperature == null, '点“先不改”不该保存')
    await expectRun('取消修改后', 3, 'DeepSeek 备用')
    await d.getByRole('button', { name: '保存' }).click()
    box = p.locator('.el-message-box', { hasText: '这次修改会影响已发布的 Agent' })
    await box.getByRole('button', { name: '确认修改' }).click()
    await d.waitFor({ state: 'hidden' })
    dep = (await admin.call('GET', '/models/deployments')).items.find((x) => x.id === spare.id)
    assert(dep.temperature === 0.3, '确认后应保存')
    await gotoAgents()
    await genRow().getByText('模型已改，要重新发布').waitFor()
    const refused = await expectRefused('确认修改后', 'MODEL_CHANGED')
    await publishUi(4)
    const e = await expectRun('重新发布后', 4, 'DeepSeek 备用')
    return `影响清单：${text.slice(0, 120)}…；先不改=未保存；确认后旧版本拒绝（${refused}）；重新发布 v4 后恢复 ${ran(e)}`
  })

  await step(13, '模型显示名称变化不触发行为差异', async () => {
    const d = await openDeployment('DeepSeek 备用')
    await field(d, '显示名称').fill('DeepSeek 备用改名')
    await d.getByRole('button', { name: '保存' }).click()
    await noBox()
    await d.waitFor({ state: 'hidden' })
    await gotoAgents()
    const row = await genRow().innerText()
    assert(!row.includes('有未发布的修改') && !row.includes('模型已改'), `改显示名后不该提示修改，实际：${row}`)
    const pub = await admin.req('POST', `/agents/${gen.id}/publish`, { release_note: '', expected_revision: (await admin.call('GET', `/agents/${gen.id}`)).revision })
    assert(pub.body.code === 'NOTHING_TO_PUBLISH', `改显示名后不该能重复发布，实际 ${pub.status} ${pub.body.code}`)
    const e = await expectRun('改显示名后', 4, 'DeepSeek 备用改名')
    return `没有影响确认；列表无修改提示；直接发布返回 NOTHING_TO_PUBLISH；执行 ${ran(e)}`
  })

  await step(14, '超时及密钥轮换不导致固定版本失效', async () => {
    const d = await openDeployment('DeepSeek 备用改名')
    await field(d, '超时').fill('120')
    await d.getByRole('button', { name: '保存' }).click()
    await noBox()
    await d.waitFor({ state: 'hidden' })
    await gotoModels('供应商')
    await pane().locator('tr', { hasText: 'DeepSeek' }).first().getByRole('button', { name: '编辑' }).click()
    const pd = p.getByRole('dialog', { name: '编辑供应商' })
    await field(pd, 'API Key').fill('sk-demo-key-rotated-0002')
    await pd.getByRole('button', { name: '保存' }).click()
    await noBox()
    await pd.waitFor({ state: 'hidden' })
    const e = await expectRun('改超时和换密钥后', 4, 'DeepSeek 备用改名')
    const full = await admin.call('GET', `/executions/${e.id}`)
    assert(full.model_trace.timeout_seconds === 120, `执行应记录新超时 120，实际 ${full.model_trace.timeout_seconds}`)
    return `两次保存都没有影响确认；执行 ${ran(e)}，记录超时 ${full.model_trace.timeout_seconds} 秒`
  })

  await step(15, '模型停用及权限撤销保护', async () => {
    await gotoModels('模型')
    let row = pane().locator('tr', { hasText: 'DeepSeek 备用改名' }).first()
    await row.getByRole('button', { name: '停用' }).click()
    await p.getByRole('dialog', { name: '请确认' }).getByRole('button', { name: '确定' }).click()
    await row.getByRole('button', { name: '启用' }).waitFor()
    const off = await expectRefused('模型停用后')
    await row.getByRole('button', { name: '启用' }).click()
    await p.getByRole('dialog', { name: '请确认' }).getByRole('button', { name: '确定' }).click()
    await row.getByRole('button', { name: '停用' }).waitFor()
    await expectRun('模型重新启用后', 4, 'DeepSeek 备用改名')
    const d = await openDeployment('DeepSeek 备用改名')
    await d.locator('.el-form-item', { hasText: '团队' }).last().locator('.el-tag__close').first().click()
    await d.getByRole('button', { name: '保存' }).click()
    // 2.3.3 起：收回授权前先提示会影响哪些 Agent（只是提示，一键继续）
    const hint = p.locator('.el-message-box', { hasText: '收回授权会影响正在用这个模型的 Agent' })
    await hint.waitFor()
    const hinted = (await hint.innerText()).includes('通用助手')
    await hint.getByRole('button', { name: '仍然收回' }).click()
    const box = p.locator('.el-message-box', { hasText: '这次修改会影响已发布的 Agent' })
    let impact = '无'
    if (await box.waitFor({ timeout: 3000 }).then(() => true, () => false)) {
      impact = (await box.innerText()).replace(/\s+/g, ' ').slice(0, 80)
      await box.getByRole('button', { name: '确认修改' }).click()
    }
    await d.waitFor({ state: 'hidden' })
    const revoked = await expectRefused('撤销授权后')
    await patchDeployment(spare.id, { scope: 'team', team_ids: [gen.team_id] })
    await expectRun('恢复授权后', 4, 'DeepSeek 备用改名')
    assert(hinted, '收回授权前的提示应列出通用助手')
    return `停用后拒绝（${off}），启用后恢复；撤销授权（先提示影响通用助手，一键仍然收回；影响确认：${impact}）后拒绝（${revoked}），恢复授权后能用`
  })

  await step(16, '执行配置追溯及敏感信息过滤', async () => {
    await p.goto(`${BASE}/executions`)
    await p.locator('tbody tr', { hasText: '通用助手' }).first().click()
    const d = p.getByRole('dialog', { name: '执行详情' })
    const cell = d.locator('.el-descriptions__cell', { hasText: '配置指纹' }).last()
    await cell.waitFor()
    const text = (await d.innerText()).replace(/\s+/g, ' ')
    assert(text.includes('deepseek-backup') && text.includes('超时 120 秒') && text.includes('http://fake-llm:9000/v1'), `管理员应看到模型名、超时、接口地址，实际：${text.slice(0, 400)}`)
    assert(!/sk-demo|rotated|Authorization|api_key/i.test(text), '执行详情不该出现密钥')
    await shot(p, '16-trace-admin')
    const e = await alice.call('GET', `/executions/${lastId}`)
    const raw = JSON.stringify(e)
    assert(e.model_trace && !('base_url' in e.model_trace), '普通用户不该看到接口地址')
    assert(!/sk-demo|rotated|api_key|authorization/i.test(raw), '普通用户的执行记录不该有密钥')
    await alice.page.goto(`${BASE}/workbench`)
    return `管理员页面显示：${text.match(/实际配置.{0,120}/)?.[0]}；普通用户接口无接口地址、无密钥`
  })

  await step(17, '旧执行记录不伪造配置（页面）', async () => {
    // 造不出 2.3.2 之前的执行；能在页面上确认的只有：凡是有配置记录的执行都显示核对过的配置，不显示占位文案
    await p.goto(`${BASE}/executions`)
    await p.locator('tbody tr').first().click()
    const d = p.getByRole('dialog', { name: '执行详情' })
    await d.getByText('实际配置').waitFor()
    const text = await d.innerText()
    return text.includes('配置指纹') ? '新执行显示配置指纹；“没有记录”文案只能由组件测试和迁移测试覆盖' : `显示：${text.match(/实际配置.{0,80}/s)?.[0]}`
  })
  await step('17b', '旧执行记录不伪造配置（模拟升级前的执行）', async () => {
    // 只在这套临时环境的临时数据库里，把一条已完成执行的追溯列清空，模拟 2.3.2 之前留下的执行
    const sql = "UPDATE execution SET model_fingerprint = NULL, model_fp_version = NULL, model_timeout_seconds = NULL WHERE id = (SELECT e.id FROM execution e JOIN agent_definition a ON a.id = e.agent_id WHERE a.name = '计算助手' AND e.status = 'COMPLETED' ORDER BY e.created_at LIMIT 1) RETURNING id"
    verifyDb()
    const id = execFileSync('docker', ['exec', DB, 'psql', '-U', 'aap', '-d', 'aap', '-tA', '-c', sql]).toString().trim().split('\n')[0]
    assert(/^[0-9a-f-]{36}$/.test(id), `没找到可模拟的执行：${id}`)
    const api = await admin.call('GET', `/executions/${id}`)
    assert(api.model_trace === null, `接口不该编造配置：${JSON.stringify(api.model_trace)}`)
    await p.goto(`${BASE}/executions`)
    await p.locator('tbody tr', { hasText: '计算助手' }).first().waitFor()
    // 列表按时间倒序，最早那条计算助手执行在最后
    await p.locator('tbody tr', { hasText: '计算助手' }).last().click()
    const d = p.getByRole('dialog', { name: '执行详情' })
    await d.getByText(id).waitFor().catch(() => {})
    const text = (await d.innerText()).replace(/\s+/g, ' ')
    assert(text.includes(id), `打开的不是被模拟的那条执行（列表分页或排序不同）`)
    assert(text.includes('没有记录：2.3.2 之前的执行不记这一项') && !text.includes('配置指纹'), `应如实显示没有记录，实际：${text.match(/实际配置.{0,100}/)?.[0]}`)
    await shot(p, '17-old-execution')
    return `接口 model_trace=null；页面显示：${text.match(/实际配置.{0,60}/)?.[0]}`
  })
} finally {
  await browser.close()
  const pass = results.filter((r) => r.ok).length
  console.log(`\n结果：${pass}/${results.length} 通过${errors.length ? `；页面脚本错误：${errors.join(' | ')}` : '；页面没有脚本错误'}`)
  if (SHOTS) writeFileSync(`${SHOTS}/governance-results.json`, JSON.stringify({ results, errors }, null, 2))
  if (pass !== results.length || errors.length) process.exitCode = 1
}
