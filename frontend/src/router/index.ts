import { createRouter, createWebHistory, type RouteMeta, type RouteRecordRaw } from 'vue-router'
import { setAuthHandler } from '@/api/http'
import { useAuth } from '@/stores/auth'

declare module 'vue-router' {
  interface RouteMeta { title?: string; icon?: string; perms?: string[]; public?: boolean; menu?: boolean; lead?: boolean }
}

/** 负责人没有系统权限，但要能进“系统管理”管自己团队的成员。 */
export const allowed = (meta: RouteMeta | undefined) => {
  const auth = useAuth()
  return auth.can(...(meta?.perms ?? [])) || (!!meta?.lead && auth.isLead)
}

export const menuRoutes: RouteRecordRaw[] = [
  { path: 'workbench', name: 'workbench', component: () => import('@/views/workbench/Workbench.vue'), meta: { title: 'AI 工作台', icon: 'ChatDotRound', perms: ['agent:use'], menu: true } },
  { path: 'agents', name: 'agents', component: () => import('@/views/agents/Agents.vue'), meta: { title: 'Agent 管理', icon: 'Cpu', perms: ['agent:manage'], menu: true } },
  { path: 'agents/:id', name: 'agent-workbench', component: () => import('@/views/agents/AgentWorkbench.vue'), meta: { title: 'Agent 工作台', perms: ['agent:manage'] } },
  { path: 'models', name: 'models', component: () => import('@/views/models/Models.vue'), meta: { title: '模型中心', icon: 'Connection', perms: ['model:manage'], menu: true } },
  { path: 'tools', name: 'tools', component: () => import('@/views/tools/Tools.vue'), meta: { title: '工具中心', icon: 'SetUp', perms: ['mcp:manage'], menu: true } },
  { path: 'skills', name: 'skills', component: () => import('@/views/Skills.vue'), meta: { title: 'Skills 管理', icon: 'Reading', perms: ['skill:manage'], menu: true } },
  { path: 'executions', name: 'executions', component: () => import('@/views/Executions.vue'), meta: { title: '执行监控', icon: 'DataLine', menu: true } },
  { path: 'system', name: 'system', component: () => import('@/views/system/System.vue'), meta: { title: '系统管理', icon: 'Setting', perms: ['user:manage', 'team:manage', 'role:manage', 'audit:view', 'org:manage'], lead: true, menu: true } },
]

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: () => import('@/views/Login.vue'), meta: { public: true, title: '登录' } },
    { path: '/password', name: 'password', component: () => import('@/views/Password.vue'), meta: { title: '修改密码' } },
    { path: '/', component: () => import('@/layouts/MainLayout.vue'), redirect: '/workbench', children: menuRoutes },
    { path: '/:rest(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuth()
  if (!auth.loaded) await auth.load()
  document.title = `${to.meta.title ?? ''} - AI Agent Platform`
  if (to.meta.public) return true
  if (!auth.me) return { name: 'login', query: { next: to.fullPath } }
  if (auth.me.must_change_password && to.name !== 'password') return { name: 'password' }
  // 这里只是不显示页面，真正的权限由后端每个接口检查
  if (!allowed(to.meta)) {
    const first = menuRoutes.find((r) => allowed(r.meta))
    return first && first.name !== to.name ? { name: first.name as string } : { name: 'login' }
  }
  return true
})

setAuthHandler((code) => {
  if (code === 'PASSWORD_CHANGE_REQUIRED') return void router.push({ name: 'password' })
  useAuth().clear()
  if (router.currentRoute.value.name !== 'login') void router.push({ name: 'login', query: { next: router.currentRoute.value.fullPath } })
})

export default router
