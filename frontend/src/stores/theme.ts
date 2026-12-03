import { defineStore } from 'pinia'
import { ref, watch } from 'vue'

/** 主题跟随系统，也可手动切换。颜色全部来自 styles.css 里的变量。 */
export const useTheme = defineStore('theme', () => {
  const saved = localStorage.getItem('aap-theme')
  const dark = ref(saved ? saved === 'dark' : window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false)
  watch(dark, (v) => document.documentElement.classList.toggle('dark', v), { immediate: true })
  function toggle() {
    dark.value = !dark.value
    localStorage.setItem('aap-theme', dark.value ? 'dark' : 'light')
  }
  return { dark, toggle }
})
