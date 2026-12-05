<script setup lang="ts">
import type { VariableDef } from '@/types'

/** 输入变量定义。在系统提示词里写 {{名字}}，开始会话时由用户填，整个会话固定。只放非敏感的业务数据。 */
const value = defineModel<VariableDef[]>({ required: true })
const emit = defineEmits<{ insert: [name: string] }>()
const blank = (): VariableDef => ({ name: '', label: '', type: 'text', required: false, default: null, options: [], max_length: 200, description: '' })
function add() { value.value = [...value.value, blank()] }
function remove(i: number) { value.value = value.value.filter((_, j) => j !== i) }
</script>
<template>
  <div>
    <p class="muted small">
      在系统提示词里写 <span class="mono">{{ '{' + '{名字}' + '}' }}</span>，用户开始会话时填写，整个会话不变。只放客户名、地区这类非敏感数据，不要放密码或密钥。
      变量值是用户填的文字，会进入系统提示词，存在提示词注入的风险；权限和安全策略都由平台强制执行，不依赖提示词。
    </p>
    <div v-for="(v, i) in value" :key="i" class="var">
      <el-input v-model="v.name" placeholder="名字，如 city" class="name" aria-label="变量名" />
      <el-input v-model="v.label" placeholder="显示名，如 城市" class="label" aria-label="显示名" />
      <el-select v-model="v.type" class="type" aria-label="类型">
        <el-option label="文字" value="text" /><el-option label="选项" value="enum" />
      </el-select>
      <el-select v-if="v.type === 'enum'" v-model="v.options" multiple filterable allow-create default-first-option placeholder="输入选项后回车" class="opts" aria-label="选项" />
      <el-input-number v-else v-model="v.max_length" :min="1" :max="2000" controls-position="right" class="len" aria-label="最大长度" />
      <el-input v-model="v.default" placeholder="默认值（可不填）" class="def" clearable aria-label="默认值" @clear="v.default = null" />
      <el-checkbox v-model="v.required">必填</el-checkbox>
      <el-button link :disabled="!v.name" @click="emit('insert', v.name)">插入提示词</el-button>
      <el-button link type="danger" @click="remove(i)">删除</el-button>
    </div>
    <el-button size="small" icon="Plus" :disabled="value.length >= 20" @click="add">添加变量</el-button>
  </div>
</template>
<style scoped>
.small { font-size: 12px; }
.var { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 8px; }
.name { width: 120px; }
.label { width: 110px; }
.type { width: 80px; }
.opts { width: 200px; }
.len { width: 100px; }
.def { width: 150px; }
</style>
