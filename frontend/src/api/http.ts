import axios, { AxiosError, type AxiosRequestConfig } from 'axios'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { Envelope } from '@/types'

export class ApiError extends Error {
  constructor(message: string, public code: string, public status: number, public traceId = '') {
    super(message)
  }
}

type AuthHandler = (code: 'UNAUTHORIZED' | 'PASSWORD_CHANGE_REQUIRED') => void
let onAuth: AuthHandler = () => {}
export const setAuthHandler = (h: AuthHandler) => { onAuth = h }

export const HEADERS = { 'X-Requested-With': 'aap' }
const LONG = new Set(['AGENT_CHECK_FAILED', 'RESOURCE_IN_USE', 'ROUTE_TEAMS_NOT_GRANTED', 'MODEL_NOT_GRANTED'])
const http = axios.create({ baseURL: '/api/v1', headers: HEADERS, timeout: 60_000 })

export interface Options extends AxiosRequestConfig { silent?: boolean }

/** 统一处理错误：401 跳登录，其他错误弹提示。silent 表示由页面自己处理。 */
export async function request<T>(method: string, url: string, options: Options = {}): Promise<T> {
  const { silent, ...config } = options
  try {
    return (await http.request<Envelope<T>>({ method, url, ...config })).data.data
  } catch (e) {
    const err = e as AxiosError<Envelope<null>>
    const body = err.response?.data
    const api = new ApiError(body?.message ?? '网络连接失败，请稍后重试', body?.code ?? 'NETWORK', err.response?.status ?? 0, body?.trace_id)
    if (api.status === 401 && api.code === 'UNAUTHORIZED') onAuth('UNAUTHORIZED')
    else if (api.code === 'PASSWORD_CHANGE_REQUIRED') onAuth('PASSWORD_CHANGE_REQUIRED')
    // 这几种错误会列出原因或使用者，文字长，用对话框，免得一闪就没了
    else if (!silent && LONG.has(api.code)) void ElMessageBox.alert(api.message, '没有完成', { type: 'warning' })
    else if (!silent) ElMessage.error(api.message)
    throw api
  }
}

export const get = <T>(url: string, params?: object, o?: Options) => request<T>('GET', url, { params, ...o })
export const post = <T>(url: string, data: object = {}, o?: Options) => request<T>('POST', url, { data, ...o })
export const put = <T>(url: string, data: object) => request<T>('PUT', url, { data })
export const patch = <T>(url: string, data: object) => request<T>('PATCH', url, { data })
export const del = <T>(url: string) => request<T>('DELETE', url)
