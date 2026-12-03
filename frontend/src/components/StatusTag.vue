<script setup lang="ts">
import { computed } from 'vue'
import { STATUS } from '@/utils/format'
const props = defineProps<{ status: string }>()
const item = computed(() => STATUS[props.status] ?? [props.status, 'info' as const])
</script>
<template><el-tag :type="item[1]" size="small" disable-transitions>{{ item[0] }}</el-tag></template>
