import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { authApi } from '@/api'
import type { Me } from '@/types'

export const useAuth = defineStore('auth', () => {
  const me = ref<Me | null>(null)
  const loaded = ref(false)
  const permissions = computed(() => new Set(me.value?.permissions ?? []))
  const can = (...codes: string[]) => codes.length === 0 || codes.some((c) => permissions.value.has(c))

  const isLead = computed(() => (me.value?.teams ?? []).some((t) => t.member_role === 'lead'))

  async function load() {
    try {
      me.value = await authApi.me()
    } catch {
      me.value = null
    }
    loaded.value = true
  }
  async function login(username: string, password: string) {
    await authApi.login(username, password)
    await load()
  }
  function clear() {
    me.value = null
  }
  async function logout() {
    await authApi.logout().catch(() => {})
    clear()
  }
  return { me, loaded, can, isLead, load, login, logout, clear }
})
