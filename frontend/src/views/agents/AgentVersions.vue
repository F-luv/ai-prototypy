<script setup lang="ts">
import type { Agent } from '@/types'
import VersionsPanel from './VersionsPanel.vue'

const agent = defineModel<Agent | null>({ required: true })
const emit = defineEmits<{ changed: [] }>()
</script>
<template>
  <el-drawer :model-value="!!agent" :title="`版本记录：${agent?.name ?? ''}`" size="620px" @close="agent = null">
    <VersionsPanel v-if="agent" :agent="agent" @changed="emit('changed')" />
  </el-drawer>
</template>
