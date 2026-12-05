<script setup lang="ts">
import { computed } from 'vue'

/** 工具、Skill 选择。能用的直接勾选；暂时不能用的折叠在下面，写明原因；已绑定但失效的也列出来，可以取消。 */
export interface Choice { id: string; label: string; description: string; usable: boolean; reason: string | null; bound: boolean; tag?: string }
const props = defineProps<{ items: Choice[]; empty: string }>()
const value = defineModel<string[]>({ required: true })
const usable = computed(() => props.items.filter((i) => i.usable))
const broken = computed(() => props.items.filter((i) => !i.usable && value.value.includes(i.id)))
const locked = computed(() => props.items.filter((i) => !i.usable && !value.value.includes(i.id)))
</script>
<template>
  <div class="res">
    <p v-if="!items.length" class="muted">{{ empty }}</p>
    <el-checkbox-group v-model="value" class="list">
      <el-checkbox v-for="i in usable" :key="i.id" :value="i.id">
        <span class="mono">{{ i.label }}</span> <el-tag v-if="i.tag" size="small" type="warning">{{ i.tag }}</el-tag>
        <span class="muted desc">{{ i.description }}</span>
      </el-checkbox>
      <el-checkbox v-for="i in broken" :key="i.id" :value="i.id" class="broken">
        <span class="mono">{{ i.label }}</span> <el-tag size="small" type="danger">{{ i.reason }}</el-tag>
        <span class="muted desc">已绑定但现在不能用，发布和调试会被拦下，可以取消勾选</span>
      </el-checkbox>
    </el-checkbox-group>
    <el-collapse v-if="locked.length" class="locked">
      <el-collapse-item :title="`需要授权才能用（${locked.length}）`" name="locked">
        <div v-for="i in locked" :key="i.id" class="locked-row">
          <span class="mono">{{ i.label }}</span> <span class="muted">{{ i.reason }}</span>
        </div>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>
<style scoped>
.list { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; }
.desc { margin-left: 8px; font-size: 12px; }
.locked { margin-top: 6px; }
.locked-row { padding: 2px 0; }
.broken :deep(.el-checkbox__label) { color: var(--el-color-danger); }
</style>
