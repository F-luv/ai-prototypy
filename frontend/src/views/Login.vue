<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/api/http'
import { useAuth } from '@/stores/auth'

const auth = useAuth()
const router = useRouter()
const route = useRoute()
const form = reactive({ username: '', password: '' })
const error = ref('')
const busy = ref(false)
async function submit() {
  if (!form.username || !form.password) return void (error.value = '请输入账号和密码')
  busy.value = true
  error.value = ''
  try {
    await auth.login(form.username, form.password)
    const next = String(route.query.next ?? '/')
    // 只允许跳回站内路径
    await router.push(/^\/(?![/\\])/.test(next) ? next : '/')
  } catch (e) {
    error.value = (e as ApiError).message
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="wrap">
    <form class="card box" @submit.prevent="submit">
      <h1>AI Agent Platform</h1>
      <p class="muted">登录后使用团队的 Agent</p>
      <el-input v-model="form.username" placeholder="账号" size="large" prefix-icon="User" autocomplete="username" autofocus />
      <el-input v-model="form.password" placeholder="密码" size="large" type="password" show-password prefix-icon="Lock" autocomplete="current-password" />
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <el-button type="primary" size="large" native-type="submit" :loading="busy">登录</el-button>
    </form>
  </div>
</template>
<style scoped>
.wrap { height: 100%; display: grid; place-items: center; }
.box { width: 360px; padding: 36px 32px; display: flex; flex-direction: column; gap: 14px; }
h1 { margin: 0; font-size: 22px; }
p { margin: -10px 0 8px; }
</style>
