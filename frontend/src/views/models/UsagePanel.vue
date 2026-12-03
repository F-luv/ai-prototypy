<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { executionApi } from '@/api'
import Chart from '@/components/Chart.vue'
import { useTheme } from '@/stores/theme'
import type { Usage } from '@/types'
import { formatDuration } from '@/utils/format'

const theme = useTheme()
const days = ref(14)
const data = ref<Usage | null>(null)
const load = async () => { data.value = await executionApi.usage(days.value).catch(() => null) }
onMounted(load)
const option = computed(() => {
  const c = theme.dark ? { text: '#93a3aa', line: '#2b383e', a: '#3a9f9a', b: '#d99a4e' } : { text: '#65737f', line: '#e2e7ec', a: '#0b6e6e', b: '#c9822f' }
  const rows = data.value?.daily ?? []
  return {
    color: [c.a, c.b], tooltip: { trigger: 'axis' }, legend: { textStyle: { color: c.text }, top: 0 },
    grid: { left: 8, right: 8, top: 36, bottom: 4, containLabel: true },
    xAxis: { type: 'category', data: rows.map((r) => r.day.slice(5)), axisLabel: { color: c.text }, axisLine: { lineStyle: { color: c.line } } },
    yAxis: { type: 'value', axisLabel: { color: c.text }, splitLine: { lineStyle: { color: c.line } } },
    series: [
      { name: '输入 Token', type: 'bar', stack: 't', barMaxWidth: 36, data: rows.map((r) => r.input_tokens) },
      { name: '输出 Token', type: 'bar', stack: 't', barMaxWidth: 36, data: rows.map((r) => r.output_tokens) },
    ],
  }
})
</script>
<template>
  <div class="toolbar">
    <el-radio-group v-model="days" @change="load"><el-radio-button :value="7">7 天</el-radio-button><el-radio-button :value="14">14 天</el-radio-button><el-radio-button :value="30">30 天</el-radio-button></el-radio-group>
    <el-button icon="Refresh" @click="load" />
  </div>
  <template v-if="data">
    <el-empty v-if="!data.daily.length" description="这段时间没有模型调用" />
    <Chart v-else :option="option" label="每日 Token 用量" />
    <h3>按模型</h3>
    <el-table :data="data.by_model" empty-text="暂无数据">
      <el-table-column label="模型" prop="name" min-width="140" /><el-table-column label="调用次数" prop="calls" /><el-table-column label="失败" prop="errors" />
      <el-table-column label="输入 Token" prop="input_tokens" /><el-table-column label="输出 Token" prop="output_tokens" />
      <el-table-column label="平均用时"><template #default="{ row }">{{ formatDuration(row.avg_duration_ms) }}</template></el-table-column>
    </el-table>
    <h3>按 Agent（前 10）</h3>
    <el-table :data="data.by_agent" empty-text="暂无数据"><el-table-column label="Agent" prop="name" min-width="140" /><el-table-column label="模型调用" prop="calls" /><el-table-column label="输入 Token" prop="input_tokens" /><el-table-column label="输出 Token" prop="output_tokens" /></el-table>
    <h3>按工具（前 10）</h3>
    <el-table :data="data.tools" empty-text="暂无数据"><el-table-column label="工具" prop="name" min-width="140" /><el-table-column label="调用次数" prop="calls" /><el-table-column label="未成功" prop="failures" /></el-table>
  </template>
</template>
<style scoped>
h3 { font-size: 14px; margin: 20px 0 8px; }
</style>
