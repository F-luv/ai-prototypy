import { ElMessage } from 'element-plus'

export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    // 非 https 环境没有剪贴板接口，改用旧办法
    const el = document.createElement('textarea')
    el.value = text
    document.body.appendChild(el)
    el.select()
    document.execCommand('copy')
    el.remove()
  }
  ElMessage.success('已复制')
}
