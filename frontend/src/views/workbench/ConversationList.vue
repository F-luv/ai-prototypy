<script setup lang="ts">
import { ElMessageBox } from 'element-plus'
import { computed, ref } from 'vue'
import { useAuth } from '@/stores/auth'
import { useChat } from '@/stores/chat'
import type { Conversation } from '@/types'

const chat = useChat()
const auth = useAuth()
const keyword = ref('')
const picked = computed(() => chat.agents.find((a) => a.id === chat.agentId))
const teams = computed(() => (auth.me?.teams ?? []).filter((t) => picked.value?.team_ids.includes(t.id)))
function change() {
  chat.pickTeam()
  chat.startNew()
}
async function onCommand(cmd: string, c: Conversation) {
  try {
    if (cmd === 'rename') {
      const { value } = await ElMessageBox.prompt('会话名称', '重命名', { inputValue: c.title, inputPattern: /^.{1,200}$/, inputErrorMessage: '请输入 1 到 200 个字' })
      await chat.rename(c, value)
    } else {
      await ElMessageBox.confirm(`删除会话“${c.title}”？`, '删除会话', { type: 'warning' })
      await chat.remove(c)
    }
  } catch {
    /* 取消操作，或错误已提示 */
  }
}
</script>
<template>
  <aside aria-label="会话">
    <div class="top">
      <el-select v-model="chat.agentId" placeholder="选择 Agent" filterable no-data-text="没有可用的 Agent" @change="change">
        <el-option v-for="a in chat.agents" :key="a.id" :label="a.name" :value="a.id">
          <div class="opt"><b>{{ a.name }}</b><span class="muted">{{ a.model_name }}</span></div>
        </el-option>
      </el-select>
      <el-select v-if="teams.length > 1" v-model="chat.teamId" size="small" @change="chat.startNew()">
        <el-option v-for="t in teams" :key="t.id" :label="`团队：${t.name}`" :value="t.id" />
      </el-select>
      <el-button type="primary" icon="Plus" :disabled="!chat.agentId" @click="chat.startNew()">新建会话</el-button>
      <el-input v-model="keyword" size="small" placeholder="搜索会话" clearable prefix-icon="Search" @keyup.enter="chat.loadConversations(keyword)" @clear="chat.loadConversations()" />
    </div>
    <div class="list">
      <p v-if="!chat.conversations.length" class="muted empty">还没有会话</p>
      <div v-for="c in chat.conversations" :key="c.id" class="row" :class="{ on: chat.current?.id === c.id }">
        <button class="open" @click="chat.open(c)"><span class="title">{{ c.title }}</span><span class="muted sub">{{ c.agent_name }}</span></button>
        <el-dropdown trigger="click" @command="(x: string) => onCommand(x, c)">
          <button class="more" title="更多操作"><el-icon><MoreFilled /></el-icon></button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="rename">重命名</el-dropdown-item>
              <el-dropdown-item command="delete">删除</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>
  </aside>
</template>
<style scoped>
aside { width: 250px; flex-shrink: 0; border-right: 1px solid var(--line); background: var(--panel-2); display: flex; flex-direction: column; }
.top { padding: 14px 12px 10px; display: flex; flex-direction: column; gap: 8px; }
.opt { display: flex; justify-content: space-between; gap: 16px; }
.list { flex: 1; overflow: auto; padding: 0 8px 12px; }
.empty { text-align: center; padding-top: 24px; }
.row { display: flex; align-items: center; border-radius: 6px; }
.row:hover { background: var(--accent-soft); }
.row.on { background: var(--accent-soft); box-shadow: inset 3px 0 var(--accent); }
.open { all: unset; flex: 1; min-width: 0; padding: 8px 4px 8px 12px; cursor: pointer; display: flex; flex-direction: column; }
.open:focus-visible { outline: 2px solid var(--accent); border-radius: 6px; }
.title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sub { font-size: 12px; }
.more { all: unset; cursor: pointer; padding: 8px; color: var(--muted); opacity: 0; }
.row:hover .more, .more:focus-visible { opacity: 1; }
</style>
