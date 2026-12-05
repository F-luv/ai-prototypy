import { ElMessage, ElMessageBox, type FormInstance } from 'element-plus'
import { ref } from 'vue'

/** 弹窗表单的通用流程：校验 → 提交 → 提示 → 关闭。 */
export function useDialog() {
  const visible = ref(false)
  const saving = ref(false)
  async function submit<T>(form: FormInstance | undefined, action: () => Promise<T>, done: (result: T) => void, message = '已保存') {
    if (form && !(await form.validate().catch(() => false))) return
    saving.value = true
    try {
      const result = await action()
      visible.value = false
      ElMessage.success(message)
      done(result)
    } catch {
      /* 错误提示由请求层统一弹出 */
    } finally {
      saving.value = false
    }
  }
  return { visible, saving, submit }
}

export async function confirmThen(text: string, action: () => Promise<unknown>, done: () => void, message = '已完成') {
  try {
    await ElMessageBox.confirm(text, '请确认', { type: 'warning' })
    await action()
    ElMessage.success(message)
    done()
  } catch {
    /* 取消，或错误已提示 */
  }
}
export const required = (label: string) => ({ required: true, message: `请填写${label}`, trigger: 'blur' })
export const codeRule = { pattern: /^[a-z0-9][a-z0-9_-]{1,49}$/, message: '小写字母、数字、下划线或短横线，至少 2 位', trigger: 'blur' }
