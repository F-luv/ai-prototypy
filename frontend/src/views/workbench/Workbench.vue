<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useChat } from '@/stores/chat'
import ChatPanel from './ChatPanel.vue'
import ConversationList from './ConversationList.vue'
import RunPanel from './RunPanel.vue'

const chat = useChat()
const showPanel = ref(localStorage.getItem('aap-panel') !== 'off')
function togglePanel() {
  showPanel.value = !showPanel.value
  localStorage.setItem('aap-panel', showPanel.value ? 'on' : 'off')
}
onMounted(async () => {
  if (chat.current?.is_test) chat.startNew()
  await Promise.all([chat.loadAgents(), chat.loadConversations()])
  if (chat.current) await chat.open(chat.current)
})
onBeforeUnmount(() => chat.leave())
</script>
<template>
  <div class="bench">
    <ConversationList />
    <ChatPanel :panel-open="showPanel" @toggle-panel="togglePanel" />
    <RunPanel v-if="showPanel" />
  </div>
</template>
<style scoped>
.bench { display: flex; height: 100%; }
</style>
