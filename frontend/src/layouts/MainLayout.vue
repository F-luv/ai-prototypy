<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { allowed, menuRoutes } from '@/router'
import { useAuth } from '@/stores/auth'
import { useTheme } from '@/stores/theme'

const auth = useAuth()
const theme = useTheme()
const router = useRouter()
const collapsed = ref(false)
const items = computed(() => menuRoutes.filter((r) => r.meta?.menu && allowed(r.meta)))
async function command(c: string) {
  if (c === 'password') return router.push({ name: 'password' })
  await auth.logout()
  await router.push({ name: 'login' })
}
</script>
<template>
  <div class="shell">
    <nav :class="{ collapsed }" aria-label="主导航">
      <div class="brand"><span class="mark">A</span><b v-if="!collapsed">Agent Platform</b></div>
      <router-link v-for="r in items" :key="r.path" :to="{ name: r.name }" class="item" :title="r.meta?.title">
        <el-icon :size="17"><component :is="r.meta?.icon" /></el-icon><span v-if="!collapsed">{{ r.meta?.title }}</span>
      </router-link>
      <span class="grow" />
      <button class="item" :title="theme.dark ? '切换到浅色' : '切换到深色'" @click="theme.toggle()">
        <el-icon :size="17"><component :is="theme.dark ? 'Sunny' : 'Moon'" /></el-icon><span v-if="!collapsed">{{ theme.dark ? '浅色' : '深色' }}</span>
      </button>
      <el-dropdown trigger="click" placement="right-end" @command="command">
        <button class="item"><el-icon :size="17"><User /></el-icon><span v-if="!collapsed">{{ auth.me?.display_name }}</span></button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="password">修改密码</el-dropdown-item>
            <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <button class="item" :title="collapsed ? '展开菜单' : '收起菜单'" @click="collapsed = !collapsed">
        <el-icon :size="17"><component :is="collapsed ? 'Expand' : 'Fold'" /></el-icon><span v-if="!collapsed">收起</span>
      </button>
    </nav>
    <main><router-view /></main>
  </div>
</template>
<style scoped>
.shell { display: flex; height: 100%; }
nav { width: 196px; background: var(--nav-bg); color: var(--nav-text); display: flex; flex-direction: column; padding: 14px 10px; gap: 2px; flex-shrink: 0; }
nav.collapsed { width: 60px; }
.brand { display: flex; align-items: center; gap: 10px; padding: 4px 6px 16px; color: #fff; white-space: nowrap; }
.mark { width: 28px; height: 28px; border-radius: 7px; background: #2a9d8f; display: grid; place-items: center; font-weight: 700; flex-shrink: 0; }
.item { all: unset; box-sizing: border-box; width: 100%; display: flex; align-items: center; gap: 10px; padding: 9px 11px; border-radius: 6px; cursor: pointer; color: inherit; font-size: 14px; white-space: nowrap; overflow: hidden; }
.item:hover { background: var(--nav-active); color: #fff; }
.item.router-link-active { background: var(--nav-active); color: #fff; }
.item:focus-visible { outline: 2px solid #4db6b0; }
.grow { flex: 1; }
main { flex: 1; min-width: 0; overflow: hidden; }
nav :deep(.el-dropdown) { width: 100%; color: inherit; }
</style>
