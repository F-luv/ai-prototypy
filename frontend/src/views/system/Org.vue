<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { onMounted, reactive } from 'vue'
import { systemApi } from '@/api'
const data = reactive({ name: '', description: '' })
onMounted(async () => {
  const o = await systemApi.org().catch(() => null)
  if (o) Object.assign(data, { name: o.name, description: o.description })
})
async function save() {
  try {
    await systemApi.updateOrg(data)
    ElMessage.success('已保存')
  } catch { /* 已提示 */ }
}
</script>
<template>
  <el-form label-position="top" style="max-width: 480px">
    <el-form-item label="组织名称"><el-input v-model="data.name" /></el-form-item>
    <el-form-item label="说明"><el-input v-model="data.description" type="textarea" :rows="3" /></el-form-item>
    <el-button type="primary" :disabled="!data.name" @click="save">保存</el-button>
  </el-form>
</template>
