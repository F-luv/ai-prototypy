import { HEADERS } from './http'

export interface SseEvent { id: string; event: string; data: Record<string, unknown> }

/** 把 SSE 文本流切成事件。跨数据块的半截内容会留到下一次。 */
export class SseParser {
  private buffer = ''

  push(chunk: string): SseEvent[] {
    this.buffer += chunk
    const blocks = this.buffer.split('\n\n')
    this.buffer = blocks.pop() ?? ''
    const out: SseEvent[] = []
    for (const block of blocks) {
      let id = '', event = '', data = ''
      for (const line of block.split('\n')) {
        if (line.startsWith('id: ')) id = line.slice(4)
        else if (line.startsWith('event: ')) event = line.slice(7)
        else if (line.startsWith('data: ')) data += line.slice(6)
      }
      if (event) out.push({ id, event, data: JSON.parse(data || '{}') })
    }
    return out
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** 读取执行过程。断线自动重连，从上次的位置继续。收到 done 才算结束。 */
export async function streamExecution(executionId: string, onEvent: (e: SseEvent) => void, signal: AbortSignal): Promise<void> {
  let lastId = '0'
  let failures = 0
  while (!signal.aborted) {
    try {
      const res = await fetch(`/api/v1/executions/${executionId}/stream`, {
        headers: { ...HEADERS, 'Last-Event-ID': lastId }, signal, credentials: 'same-origin',
      })
      if (res.status >= 400 && res.status < 500) throw new Error('STREAM_REJECTED')
      if (!res.ok || !res.body) throw new Error('STREAM_UNAVAILABLE')
      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
      const parser = new SseParser()
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        failures = 0
        for (const e of parser.push(value)) {
          if (e.id) lastId = e.id
          onEvent(e)
          if (e.event === 'done') return
        }
      }
    } catch (e) {
      if (signal.aborted) return
      if ((e as Error).message === 'STREAM_REJECTED' || ++failures > 8) throw e
    }
    await sleep(Math.min(500 * 2 ** failures, 8000))
  }
}
