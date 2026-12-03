<script setup lang="ts" generic="Row extends object">
import { onMounted, ref, shallowRef } from 'vue'
import type { Page } from '@/types'

/** 统一表格：搜索、筛选、分页都在这里。 */
const props = defineProps<{
  load: (p: Record<string, unknown>) => Promise<Page<Row>>
  searchable?: string
  pageSize?: number
  clickable?: boolean
}>()
const emit = defineEmits<{ row: [row: Row] }>()
const rows = shallowRef<Row[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(props.pageSize ?? 20)
const keyword = ref('')
const loading = ref(false)

async function reload(reset = false) {
  if (reset) page.value = 1
  loading.value = true
  try {
    const r = await props.load({ page: page.value, size: size.value, ...(keyword.value ? { keyword: keyword.value } : {}) })
    rows.value = r.items
    total.value = r.total
    if (!r.items.length && page.value > 1) {
      page.value = 1
      await reload()
    }
  } catch {
    rows.value = [] // 错误提示由请求层统一弹出
  } finally {
    loading.value = false
  }
}
onMounted(() => reload())
defineExpose({ reload })
</script>
<template>
  <div class="toolbar">
    <el-input v-if="searchable" v-model="keyword" :placeholder="searchable" clearable style="width: 240px" prefix-icon="Search" @keyup.enter="reload(true)" @clear="reload(true)" />
    <slot name="filters" :reload="() => reload(true)" />
    <el-button icon="Refresh" title="刷新" @click="reload()" />
    <span class="grow" />
    <slot name="actions" />
  </div>
  <el-table v-loading="loading" :data="rows" :row-style="clickable ? { cursor: 'pointer' } : undefined" empty-text="暂无数据" @row-click="(r: Row) => emit('row', r)">
    <slot />
  </el-table>
  <div class="pager">
    <el-pagination v-model:current-page="page" v-model:page-size="size" :total="total" :page-sizes="[10, 20, 50, 100]" layout="total, sizes, prev, pager, next" @change="reload()" />
  </div>
</template>
