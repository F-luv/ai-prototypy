<script setup lang="ts">
import { ref } from 'vue'
import { useAuth } from '@/stores/auth'
import Audit from './Audit.vue'
import Org from './Org.vue'
import Roles from './Roles.vue'
import Teams from './Teams.vue'
import Users from './Users.vue'
const auth = useAuth()
const canTeams = auth.can('team:manage') || auth.isLead
const tab = ref(auth.can('user:manage') ? 'users' : canTeams ? 'teams' : auth.can('role:manage') ? 'roles' : auth.can('org:manage') ? 'org' : 'audit')
</script>
<template>
  <div class="page">
    <div class="page-head"><h1>系统管理</h1></div>
    <div class="card">
      <el-tabs v-model="tab">
        <el-tab-pane v-if="auth.can('user:manage')" label="用户" name="users" lazy><Users /></el-tab-pane>
        <el-tab-pane v-if="canTeams" label="团队" name="teams" lazy><Teams /></el-tab-pane>
        <el-tab-pane v-if="auth.can('role:manage')" label="角色" name="roles" lazy><Roles /></el-tab-pane>
        <el-tab-pane v-if="auth.can('org:manage')" label="组织" name="org" lazy><Org /></el-tab-pane>
        <el-tab-pane v-if="auth.can('audit:view')" label="审计日志" name="audit" lazy><Audit /></el-tab-pane>
      </el-tabs>
    </div>
  </div>
</template>
