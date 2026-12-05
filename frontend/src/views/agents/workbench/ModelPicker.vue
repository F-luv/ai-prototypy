<script setup lang="ts">
import { computed } from 'vue'
import type { RouteChoice } from '@/types'
import { RUNTIMES } from '@/utils/format'

/** 选模型：先看模型名，路由是次要信息。不能给这个 Agent 用的也列出来（灰掉），并说明原因和怎么办。 */
const props = defineProps<{ routes: RouteChoice[]; needsTools: boolean; canCreateRoute: boolean }>()
const value = defineModel<string>({ required: true })
const emit = defineEmits<{ createRoute: [] }>()
const chosen = computed(() => props.routes.find((r) => r.id === value.value) ?? null)
const TOOL_CALLS = { verified: '测试确认支持工具调用', declared: '管理员声明支持工具调用，还没测试确认', failed: '测试显示不支持工具调用', missing: '没有声明支持工具调用' }
const toolProblem = computed(() => props.needsTools && chosen.value && ['failed', 'missing'].includes(chosen.value.tool_calls))
</script>
<template>
  <div class="picker">
    <div class="row">
      <el-select v-model="value" filterable placeholder="选择模型" class="grow" no-data-text="没有可用的模型" aria-label="模型">
        <el-option v-for="r in routes" :key="r.id" :value="r.id" :label="`${r.deployment_name}（${r.model_name}）`" :disabled="!r.usable && !r.bound">
          <div class="opt">
            <span>{{ r.deployment_name }} <span class="muted">（{{ r.model_name }}）</span></span>
            <span class="muted small">{{ r.usable ? `路由 ${r.name}${r.is_default ? ' · 默认' : ''}` : r.errors[0]?.message }}</span>
          </div>
        </el-option>
      </el-select>
      <el-button v-if="canCreateRoute" @click="emit('createRoute')">新建路由</el-button>
    </div>
    <div v-if="chosen" class="state">
      <span class="muted">{{ chosen.provider_name }} · {{ RUNTIMES[chosen.runtime_type] ?? chosen.runtime_type }} · 路由 {{ chosen.name }}</span>
      <span v-if="chosen.base_url" class="muted mono"> · {{ chosen.base_url }}</span>
      <el-alert v-for="e in chosen.errors" :key="e.code" type="error" :closable="false" show-icon :title="e.message" :description="e.hint" />
      <el-alert v-for="w in chosen.warnings" :key="w.code" type="warning" :closable="false" show-icon :title="w.message" :description="w.hint" />
      <el-alert v-if="toolProblem" type="error" :closable="false" show-icon :title="`绑定了工具，但${TOOL_CALLS[chosen.tool_calls]}`" description="换一个支持工具调用的模型，或者去掉工具" />
      <span v-else-if="needsTools" class="muted small">{{ TOOL_CALLS[chosen.tool_calls] }}</span>
    </div>
    <p v-else-if="!routes.some((r) => r.usable)" class="muted">没有能给这个 Agent 用的模型。请模型管理员添加模型、授权给归属团队，并建好路由。</p>
  </div>
</template>
<style scoped>
.picker { display: flex; flex-direction: column; gap: 6px; width: 100%; }
.row { display: flex; gap: 8px; }
.grow { flex: 1; }
.opt { display: flex; justify-content: space-between; gap: 16px; }
.small { font-size: 12px; }
.state { display: flex; flex-direction: column; gap: 4px; }
</style>
