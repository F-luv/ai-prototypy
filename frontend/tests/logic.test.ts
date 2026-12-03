import { describe, expect, it, vi } from 'vitest'
import { SseParser, streamExecution } from '@/api/sse'
import { applyEvent, newRun, replay } from '@/stores/run'
import type { Execution } from '@/types'
import { renderMarkdown } from '@/utils/markdown'

const base = { id: 'e1', status: 'QUEUED', error_message: null, cancel_requested_at: null }

describe('SSE 解析', () => {
  it('能拼接被切断的数据块', () => {
    const p = new SseParser()
    expect(p.push('id: 1-0\nevent: text_de')).toEqual([])
    const out = p.push('lta\ndata: {"text":"你"}\n\n: ping\n\nevent: done\ndata: {"status":"COMPLETED"}\n\n')
    expect(out.map((e) => e.event)).toEqual(['text_delta', 'done'])
    expect(out[0]).toEqual({ id: '1-0', event: 'text_delta', data: { text: '你' } })
  })

  it('断线后从上次的位置继续，收到 done 才结束', async () => {
    const bodies = ['id: 1-0\nevent: text_delta\ndata: {"text":"a"}\n\n', 'id: 2-0\nevent: done\ndata: {"status":"COMPLETED"}\n\n']
    const seen: string[] = []
    const f = vi.fn(async (_: string, init: RequestInit) => {
      seen.push((init.headers as Record<string, string>)['Last-Event-ID'])
      return new Response(bodies.shift())
    })
    vi.stubGlobal('fetch', f)
    const events: string[] = []
    await streamExecution('e1', (e) => events.push(e.event), new AbortController().signal)
    expect(seen).toEqual(['0', '1-0'])
    expect(events).toEqual(['text_delta', 'done'])
  })

  it('没有权限时直接报错，不反复重试', async () => {
    const f = vi.fn(async () => new Response('', { status: 404 }))
    vi.stubGlobal('fetch', f)
    await expect(streamExecution('e1', () => {}, new AbortController().signal)).rejects.toThrow('STREAM_REJECTED')
    expect(f).toHaveBeenCalledTimes(1)
  })
})

describe('执行状态', () => {
  it('工具前的说明挪到步骤里，最终回答单独显示', () => {
    const r = newRun(base)
    applyEvent(r, 'text_delta', { text: '我来算' })
    applyEvent(r, 'note', { text: '我来算' })
    applyEvent(r, 'tool_call', { id: 't', tool_name: 'add', status: 'RUNNING' })
    applyEvent(r, 'tool_call', { id: 't', tool_name: 'add', status: 'SUCCESS', duration_ms: 5, summary: '3' })
    applyEvent(r, 'text_delta', { text: '结果是 3' })
    expect(r.text).toBe('结果是 3')
    expect(r.steps).toHaveLength(2)
    expect(r.steps[1]).toMatchObject({ kind: 'tool', status: 'SUCCESS', summary: '3' })
  })

  it('请求取消不等于已取消', () => {
    const r = newRun({ ...base, status: 'RUNNING' })
    r.cancelRequested = true
    expect(r.status).toBe('RUNNING')
    applyEvent(r, 'done', { status: 'CANCELLED' })
    expect(r.status).toBe('CANCELLED')
  })

  it('等待确认和 Token 累计', () => {
    const r = newRun(base)
    applyEvent(r, 'status', { status: 'WAITING_APPROVAL', tool_call_id: 't1', tool_name: 'rm' })
    expect(r.pendingApproval).toEqual({ toolCallId: 't1', toolName: 'rm' })
    applyEvent(r, 'status', { status: 'RUNNING' })
    expect(r.pendingApproval).toBeNull()
    applyEvent(r, 'model_call', { input_tokens: 3, output_tokens: 4 })
    applyEvent(r, 'model_call', { input_tokens: 3, output_tokens: 4 })
    expect([r.inputTokens, r.outputTokens, r.modelCalls]).toEqual([6, 8, 2])
  })

  it('能用历史事件还原', () => {
    const e = { ...base, status: 'FAILED', error_message: '出错' } as Execution
    const r = replay(e, [{ seq: 1, event_type: 'status', payload: { status: 'RUNNING' }, created_at: '' }])
    expect(r.status).toBe('FAILED')
    expect(r.error).toBe('出错')
  })
})

describe('Markdown 安全', () => {
  it.each(['<img src=x onerror=alert(1)>', '<script>alert(1)</script>', '[x](javascript:alert(1))', '<iframe src=//e></iframe>'])('%s 不会变成可执行内容', (s) => {
    const el = document.createElement('div')
    el.innerHTML = renderMarkdown(s)
    expect(el.querySelector('img,script,iframe')).toBeNull()
    expect([...el.querySelectorAll('a')].some((a) => a.href.startsWith('javascript'))).toBe(false)
  })
  it('不加载外部图片', () => {
    expect(renderMarkdown('![a](https://evil.com/?q=secret)')).not.toContain('evil.com')
  })
  it('代码块有语言和复制按钮', () => {
    const html = renderMarkdown('```python\nprint(1)\n```')
    expect(html).toContain('python')
    expect(html).toContain('data-copy')
  })
})
