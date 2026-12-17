import { request } from './client'
import { t } from '../i18n'

/** The stream broke after it had started (network drop, Mac asleep, tab in the background). */
export class StreamDropError extends Error {
  constructor() {
    super(t('common.error.connectionLost'))
  }
}

export interface SseEvent {
  event: string
  data: unknown
  /** The `id:` field of this event, if it had one. Studio numbers chat events as "<run>-<n>". */
  id?: string
}

/** No byte for this long (the server pings every 15 s): treat the connection as dead. */
export const STREAM_IDLE_MS = 45_000
/**
 * The page is back (Mac woke up, tab in front again, network back) and nothing arrived for this
 * long: reconnect right away instead of waiting for the idle timer. Timers may not count the
 * time the Mac slept, so the idle timer alone could take minutes after waking.
 */
export const STREAM_WAKE_MS = 20_000

/**
 * Incremental Server-Sent-Events parser. Feed it decoded text chunks in any split;
 * complete events come out in order. Pure, so it is easy to test.
 */
export class SseParser {
  private buffer = ''
  private eventName = 'message'
  private dataLines: string[] = []
  private eventId: string | undefined
  private onEvent: (ev: SseEvent) => void

  constructor(onEvent: (ev: SseEvent) => void) {
    this.onEvent = onEvent
  }

  feed(chunk: string): void {
    this.buffer += chunk
    let nl: number
    while ((nl = this.buffer.search(/\r\n|\r|\n/)) !== -1) {
      // sse-starlette ends lines with \r\n. A lone \r at the very end of the buffer may be
      // the first half of a \r\n split across two network chunks: wait for more data.
      if (this.buffer[nl] === '\r' && nl === this.buffer.length - 1) break
      const line = this.buffer.slice(0, nl)
      const sepLen = this.buffer.startsWith('\r\n', nl) ? 2 : 1
      this.buffer = this.buffer.slice(nl + sepLen)
      this.line(line)
    }
  }

  /** The stream ended: flush a trailing line without terminator and a last event without blank line. */
  end(): void {
    for (const line of this.buffer.split(/\r\n|\r|\n/)) if (line) this.line(line)
    this.buffer = ''
    this.dispatch()
  }

  private dispatch(): void {
    if (this.dataLines.length === 0) {
      this.eventName = 'message'
      this.eventId = undefined
      return
    }
    const raw = this.dataLines.join('\n')
    let data: unknown = raw
    try {
      data = JSON.parse(raw)
    } catch {
      /* plain text payload */
    }
    const ev: SseEvent = { event: this.eventName, data }
    if (this.eventId !== undefined) ev.id = this.eventId
    this.eventName = 'message'
    this.eventId = undefined
    this.dataLines = []
    this.onEvent(ev)
  }

  private line(line: string): void {
    if (line === '') {
      this.dispatch()
    } else if (line.startsWith(':')) {
      // comment / keep-alive
    } else {
      const colon = line.indexOf(':')
      const field = colon === -1 ? line : line.slice(0, colon)
      let val = colon === -1 ? '' : line.slice(colon + 1)
      if (val.startsWith(' ')) val = val.slice(1)
      if (field === 'event') this.eventName = val
      else if (field === 'data') this.dataLines.push(val)
      else if (field === 'id' && !val.includes('\0')) this.eventId = val
    }
  }
}

/** "<run>-<n>" → { run, seq }. Anything else → null. */
export function parseEventId(id: string | undefined): { run: string; seq: number } | null {
  if (!id) return null
  const dash = id.lastIndexOf('-')
  if (dash <= 0) return null
  const seq = Number(id.slice(dash + 1))
  if (!Number.isInteger(seq) || seq < 1) return null
  return { run: id.slice(0, dash), seq }
}

export interface StreamOptions {
  signal?: AbortSignal
  /** Give up (StreamDropError) when nothing, not even a ping, arrived for this long. 0 = never. */
  idleMs?: number
}

/** Read an SSE response body to the end. Throws StreamDropError when the connection breaks. */
export async function readSse(res: Response, onEvent: (ev: SseEvent) => void, opts: StreamOptions = {}): Promise<void> {
  if (!res.body) throw new Error(t('common.error.emptyResponse'))
  const { signal, idleMs = STREAM_IDLE_MS } = opts
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  const parser = new SseParser(onEvent)
  let idle = false
  let timer: ReturnType<typeof setTimeout> | undefined
  let lastByte = Date.now()
  const giveUp = () => {
    idle = true
    reader.cancel().catch(() => {})
  }
  const arm = () => {
    lastByte = Date.now()
    if (!idleMs) return
    clearTimeout(timer)
    timer = setTimeout(giveUp, idleMs)
  }
  const onWake = () => {
    if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return
    if (Date.now() - lastByte > STREAM_WAKE_MS) giveUp()
  }
  const watchWake = idleMs > 0 && typeof window !== 'undefined' && typeof document !== 'undefined'
  if (watchWake) {
    document.addEventListener('visibilitychange', onWake)
    window.addEventListener('online', onWake)
    window.addEventListener('pageshow', onWake)
  }
  try {
    arm()
    for (;;) {
      let chunk: ReadableStreamReadResult<string>
      try {
        chunk = await reader.read()
      } catch (err) {
        if (signal?.aborted || (err instanceof DOMException && err.name === 'AbortError')) throw err
        throw new StreamDropError()
      }
      if (idle) throw new StreamDropError()
      if (chunk.done) break
      arm()
      parser.feed(chunk.value)
    }
  } finally {
    clearTimeout(timer)
    if (watchWake) {
      document.removeEventListener('visibilitychange', onWake)
      window.removeEventListener('online', onWake)
      window.removeEventListener('pageshow', onWake)
    }
  }
  parser.end()
}

/**
 * POST a JSON body and read the response as a Server-Sent-Events stream.
 * Each complete event is passed to `onEvent`. Resolves when the stream ends.
 */
export async function postStream(
  path: string,
  payload: unknown,
  onEvent: (ev: SseEvent) => void,
  signal?: AbortSignal,
  opts: Omit<StreamOptions, 'signal'> = {},
): Promise<void> {
  const res = await request(path, {
    method: 'POST',
    body: JSON.stringify(payload),
    headers: { Accept: 'text/event-stream' },
    signal,
  })
  await readSse(res, onEvent, { ...opts, signal })
}

/** GET an SSE stream (used to resume a chat answer: `/api/chats/{id}/stream?run=…&after=n`). */
export async function getStream(
  path: string,
  onEvent: (ev: SseEvent) => void,
  signal?: AbortSignal,
  opts: Omit<StreamOptions, 'signal'> = {},
): Promise<void> {
  const res = await request(path, { headers: { Accept: 'text/event-stream' }, signal, cache: 'no-store' })
  await readSse(res, onEvent, { ...opts, signal })
}

/** Pull the text chunk out of a token/thinking event, tolerant of field naming. */
export function chunkText(data: unknown): string {
  if (typeof data === 'string') return data
  if (data && typeof data === 'object') {
    const d = data as Record<string, unknown>
    for (const k of ['text', 'token', 'delta', 'content', 'chunk']) {
      if (typeof d[k] === 'string') return d[k] as string
    }
  }
  return ''
}

export function detailText(data: unknown, fallback: string): string {
  if (typeof data === 'string' && data) return data
  if (data && typeof data === 'object') {
    const d = data as Record<string, unknown>
    for (const k of ['detail', 'message', 'error', 'reason']) {
      if (typeof d[k] === 'string' && d[k]) return d[k] as string
    }
  }
  return fallback
}
