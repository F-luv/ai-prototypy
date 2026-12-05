<script setup lang="ts">
import { watch } from 'vue'
import type { VariableDef } from '@/types'

/** 新建会话前填输入变量。值整个会话固定；不要填密码、密钥。 */
const props = defineProps<{ defs: VariableDef[] }>()
const values = defineModel<Record<string, string>>({ required: true })
// 换了一组定义时，按作者写的默认值重新填
watch(() => props.defs, (defs) => {
  values.value = Object.fromEntries(defs.map((d) => [d.name, values.value[d.name] ?? d.default ?? '']))
}, { immediate: true })
</script>
<template>
  <div class="vars">
    <p class="muted">这些值会填进系统提示词，整个会话固定，要改就新建会话。不要填写密码、密钥等敏感信息。</p>
    <el-form label-position="top" size="small">
      <el-form-item v-for="d in defs" :key="d.name" :label="d.label || d.name" :required="d.required">
        <el-select v-if="d.type === 'enum'" v-model="values[d.name]" :placeholder="d.description || '请选择'" clearable>
          <el-option v-for="o in d.options" :key="o" :label="o" :value="o" />
        </el-select>
        <el-input v-else v-model="values[d.name]" :maxlength="d.max_length ?? 500" :placeholder="d.description" show-word-limit />
      </el-form-item>
    </el-form>
  </div>
</template>
<style scoped>
.vars { text-align: left; max-width: 520px; margin: 16px auto 0; }
</style>
