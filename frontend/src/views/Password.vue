<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { authApi } from '@/api'
import { useAuth } from '@/stores/auth'

const auth = useAuth()
const router = useRouter()
const form = reactive({ old: '', next: '', again: '' })
const busy = ref(false)
async function submit() {
  if (form.next !== form.again) return void ElMessage.error('两次输入的新密码不一致')
  busy.value = true
  try {
    await authApi.changePassword(form.old, form.next)
    ElMessage.success('密码已修改，请重新登录')
    auth.clear()
    await router.push({ name: 'login' })
  } catch {
    /* 已提示 */
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="wrap">
    <form class="card box" @submit.prevent="submit">
      <h2>修改密码</h2>
      <el-alert v-if="auth.me?.must_change_password" title="首次登录需要修改初始密码" type="warning" :closable="false" />
      <el-input v-model="form.old" type="password" show-password placeholder="原密码" autocomplete="current-password" />
      <el-input v-model="form.next" type="password" show-password placeholder="新密码（至少 10 位，含字母和数字）" autocomplete="new-password" />
      <el-input v-model="form.again" type="password" show-password placeholder="再输一次新密码" autocomplete="new-password" />
      <el-button type="primary" native-type="submit" :loading="busy" :disabled="!form.old || !form.next">保存</el-button>
      <el-button v-if="!auth.me?.must_change_password" text @click="router.back()">返回</el-button>
    </form>
  </div>
</template>
<style scoped>
.wrap { height: 100%; display: grid; place-items: center; }
.box { width: 380px; padding: 28px; display: flex; flex-direction: column; gap: 14px; }
.box :deep(.el-button + .el-button) { margin-left: 0; }
h2 { margin: 0; }
</style>
