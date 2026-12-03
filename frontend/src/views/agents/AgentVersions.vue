<script setup lang="ts">
import { ref, watch } from 'vue'
import { agentApi } from '@/api'
import type { Agent, AgentVersion } from '@/types'
import { formatTime } from '@/utils/format'

const agent = defineModel<Agent | null>({ required: true })
const items = ref<AgentVersion[]>([])
watch(agent, async (a) => { items.value = a ? await agentApi.versions(a.id).catch(() => []) : [] })
</script>
<template>
  <el-drawer :model-value="!!agent" :title="`版本记录：${agent?.name ?? ''}`" size="560px" @close="agent = null">
    <p class="muted">已发布的版本不能修改，历史执行始终对应当时的版本。</p>
    <el-collapse>
      <el-collapse-item v-for="v in items" :key="v.id" :name="v.id">
        <template #title><b>v{{ v.version_no }}</b>&nbsp;<span class="muted">{{ formatTime(v.created_at) }} · {{ v.release_note }}</span></template>
        <p>最大轮数 {{ v.max_turns }} · 工具：{{ v.tools.map((t) => t.tool_name).join('、') || '无' }} · Skills：{{ v.skills.map((s) => `${s.name} v${s.version_no}`).join('、') || '无' }}</p>
        <pre class="json">{{ v.system_prompt || '（空）' }}</pre>
      </el-collapse-item>
    </el-collapse>
  </el-drawer>
</template>
