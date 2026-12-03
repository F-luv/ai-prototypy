<script setup lang="ts">
import { ref } from 'vue'
import { useAuth } from '@/stores/auth'
import Deployments from './Deployments.vue'
import Providers from './Providers.vue'
import Routes from './Routes.vue'
import UsagePanel from './UsagePanel.vue'

const tab = ref('deployments')
const auth = useAuth()
</script>
<template>
  <div class="page">
    <div class="page-head"><h1>模型中心</h1><span class="muted">供应商 → 模型 → 路由。Agent 绑定的是路由，换模型不用改 Agent</span></div>
    <div class="card">
      <el-tabs v-model="tab">
        <el-tab-pane label="模型" name="deployments" lazy><Deployments /></el-tab-pane>
        <el-tab-pane label="供应商" name="providers" lazy><Providers /></el-tab-pane>
        <el-tab-pane label="路由" name="routes" lazy><Routes /></el-tab-pane>
        <el-tab-pane v-if="auth.can('execution:view_all')" label="用量统计" name="usage" lazy><UsagePanel /></el-tab-pane>
      </el-tabs>
    </div>
  </div>
</template>
