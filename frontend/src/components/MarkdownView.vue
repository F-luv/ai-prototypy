<script setup lang="ts">
import { computed } from 'vue'
import { copyText } from '@/utils/clipboard'
import { renderMarkdown } from '@/utils/markdown'

const props = defineProps<{ text: string }>()
const html = computed(() => renderMarkdown(props.text))
function onClick(e: MouseEvent) {
  const btn = (e.target as HTMLElement).closest('[data-copy]')
  const code = btn?.closest('pre')?.querySelector('code')
  if (code) void copyText(code.textContent ?? '')
}
</script>
<template>
  <!-- eslint-disable-next-line vue/no-v-html -- 内容已经过 DOMPurify 清洗 -->
  <div class="md" @click="onClick" v-html="html" />
</template>
<style>
.md { word-break: break-word; }
.md > :first-child { margin-top: 0; }
.md > :last-child { margin-bottom: 0; }
.md h1, .md h2, .md h3 { font-size: 1.1em; margin: 1em 0 0.4em; }
.md table { border-collapse: collapse; display: block; overflow-x: auto; }
.md th, .md td { border: 1px solid var(--line); padding: 4px 10px; }
.md a { color: var(--accent); }
.md :not(pre) > code { background: var(--code-bg); padding: 1px 5px; border-radius: 4px; font-size: 0.92em; }
.md .code-block { background: var(--code-bg); border: 1px solid var(--line); border-radius: 6px; overflow: hidden; margin: 10px 0; }
.md .code-block > code { display: block; padding: 10px 12px; overflow-x: auto; font-size: 13px; }
.md .code-head { display: flex; justify-content: space-between; padding: 3px 10px; border-bottom: 1px solid var(--line); color: var(--muted); font-size: 12px; }
.md .code-head button { all: unset; cursor: pointer; color: var(--accent); }
.hljs-keyword, .hljs-built_in, .hljs-literal { color: var(--accent); }
.hljs-string, .hljs-attr { color: #a5622a; }
.hljs-comment { color: var(--muted); }
.hljs-number { color: #3d6fb4; }
html.dark .hljs-string, html.dark .hljs-attr { color: #dba36f; }
html.dark .hljs-number { color: #8fb7ea; }
</style>
