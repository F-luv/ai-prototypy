<script setup lang="ts">
import type { ModelParams, ParamSupport } from '@/types'

/** Agent 级模型参数。不填就沿用模型中心的配置，不额外发送。模型不支持的不能填。 */
defineProps<{ support: ParamSupport | null }>()
const value = defineModel<ModelParams>({ required: true })
function set(key: keyof ModelParams, v: number | null | undefined) {
  const next = { ...value.value }
  if (v == null) delete next[key]
  else next[key] = v
  value.value = next
}
</script>
<template>
  <div v-if="!support" class="muted">先选一个模型，才能看到它能接受哪些参数。</div>
  <div v-else class="params">
    <el-form-item label="Temperature">
      <el-input-number :model-value="value.temperature ?? undefined" :min="0" :max="2" :step="0.1" :disabled="support.temperature.status === 'unsupported'"
        :value-on-clear="null" placeholder="沿用模型" controls-position="right" @update:model-value="(v: number | null | undefined) => set('temperature', v)" />
      <span class="muted note">{{ support.temperature.note }}<template v-if="support.temperature.status === 'unverified'">（未验证）</template></span>
    </el-form-item>
    <el-form-item label="最大输出 Token">
      <el-input-number :model-value="value.max_output_tokens ?? undefined" :min="16" :max="support.max_output_tokens.cap ?? 200000"
        :value-on-clear="null" placeholder="沿用模型" controls-position="right" @update:model-value="(v: number | null | undefined) => set('max_output_tokens', v)" />
      <span class="muted note">{{ support.max_output_tokens.note }}</span>
    </el-form-item>
  </div>
</template>
<style scoped>
.note { margin-left: 10px; font-size: 12px; }
</style>
