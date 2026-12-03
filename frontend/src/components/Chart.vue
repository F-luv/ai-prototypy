<script setup lang="ts">
import { BarChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { init, use, type EChartsCoreOption, type EChartsType } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

use([BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
const props = defineProps<{ option: EChartsCoreOption; label: string }>()
const el = ref<HTMLElement>()
let chart: EChartsType | undefined
let ro: ResizeObserver | undefined
onMounted(() => {
  if (!el.value) return
  chart = init(el.value)
  chart.setOption(props.option)
  ro = new ResizeObserver(() => chart?.resize())
  ro.observe(el.value)
})
watch(() => props.option, (o) => chart?.setOption(o, true))
onBeforeUnmount(() => { ro?.disconnect(); chart?.dispose() })
</script>
<template><div ref="el" class="chart" role="img" :aria-label="label" /></template>
<style scoped>
.chart { width: 100%; height: 280px; }
</style>
