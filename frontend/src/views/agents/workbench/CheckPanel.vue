<script setup lang="ts">
import { ref, watch } from 'vue'
import { agentApi } from '@/api'
import type { AgentCheck } from '@/types'

/** 检查结果：草稿能不能发布（和发布用同一套规则），线上版本能不能启用。只读。 */
const props = defineProps<{ agentId: string; revision: number; dirty: boolean }>()
const report = ref<AgentCheck | null>(null)
const loading = ref(false)
async function load() {
  loading.value = true
  report.value = await agentApi.check(props.agentId).catch(() => null)
  loading.value = false
}
watch(() => [props.agentId, props.revision], load, { immediate: true })
defineExpose({ load })
</script>
<template>
  <div class="check" v-loading="loading">
    <div class="bar"><span class="muted">按已保存的草稿检查（rev {{ revision }}）</span><el-button size="small" icon="Refresh" @click="load">重新检查</el-button></div>
    <el-alert v-if="dirty" type="warning" :closable="false" title="有未保存的修改，检查的是上一次保存的内容" />
    <template v-if="report">
      <h4>草稿能不能发布</h4>
      <el-alert v-for="e in report.draft.errors" :key="e.code + e.message" :title="e.message" type="error" :closable="false" show-icon />
      <el-alert v-for="w in report.draft.warnings" :key="w.code + w.message" :title="w.message" type="warning" :closable="false" show-icon />
      <el-alert v-if="report.draft.ok && !report.draft.warnings.length" title="检查通过" type="success" :closable="false" show-icon />
      <template v-if="report.current">
        <h4>线上版本能不能启用</h4>
        <el-alert v-for="e in report.current.errors" :key="e.code + e.message" :title="e.message" type="error" :closable="false" show-icon />
        <el-alert v-if="report.current.ok" title="线上版本可以启用" type="success" :closable="false" show-icon />
      </template>
    </template>
  </div>
</template>
<style scoped>
.check { padding: 12px; display: flex; flex-direction: column; gap: 6px; }
.bar { display: flex; justify-content: space-between; align-items: center; }
h4 { margin: 10px 0 2px; }
</style>
