<script setup lang="ts">
import { ref } from 'vue'
import Servers from './Servers.vue'
import ToolList from './ToolList.vue'
const tab = ref('servers')
</script>
<template>
  <div class="page">
    <div class="page-head"><h1>工具中心</h1><span class="muted">先登记 MCP 服务，再获取工具，最后启用并授权给团队</span></div>
    <div class="card">
      <el-tabs v-model="tab">
        <el-tab-pane label="MCP 服务" name="servers" lazy><Servers /></el-tab-pane>
        <el-tab-pane label="工具" name="tools" lazy><ToolList /></el-tab-pane>
      </el-tabs>
    </div>
  </div>
</template>
