import { request } from './client'

/** The stream broke after it had started (network drop, iPhone locked, Safari in the background). */
export class StreamDropError extends Error {
  constructor() {
    super('Verbindung unterbrochen.')
  }
}

export interface SseEvent {
  event: string
  data: unknown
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
): Promise<void> {
  const res = await request(path, {
    method: 'POST',
    body: JSON.stringify(payload),
    headers: { Accept: 'text/event-stream' },
    signal,
  })
  if (!res.body) throw new Error('Leere Antwort vom Server.')

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  let eventName = 'message'
  let dataLines: string[] = []

  const dispatch = () => {
    if (dataLines.length === 0) {
      eventName = 'message'
      return
    }
    const raw = dataLines.join('\n')
    let data: unknown = raw
    try {
      data = JSON.parse(raw)
    } catch {
      /* plain text payload */
    }
    onEvent({ event: eventName, data })
    eventName = 'message'
    dataLines = []
  }

  const handleLine = (line: string) => {
    if (line === '') {
      dispatch()
    } else if (line.startsWith(':')) {
      // comment / keep-alive
    } else {
      const colon = line.indexOf(':')
      const field = colon === -1 ? line : line.slice(0, colon)
      let val = colon === -1 ? '' : line.slice(colon + 1)
      if (val.startsWith(' ')) val = val.slice(1)
      if (field === 'event') eventName = val
      else if (field === 'data') dataLines.push(val)
    }
  }

  for (;;) {
    let chunk: ReadableStreamReadResult<string>
    try {
      chunk = await reader.read()
    } catch (err) {
      if (signal?.aborted || (err instanceof DOMException && err.name === 'AbortError')) throw err
      throw new StreamDropError()
    }
    if (chunk.done) break
    buffer += chunk.value
    let nl: number
    while ((nl = buffer.search(/\r\n|\r|\n/)) !== -1) {
      // sse-starlette ends lines with \r\n. A lone \r at the very end of the buffer may be
      // the first half of a \r\n split across two network chunks: wait for more data.
      if (buffer[nl] === '\r' && nl === buffer.length - 1) break
      const line = buffer.slice(0, nl)
      const sepLen = buffer.startsWith('\r\n', nl) ? 2 : 1
      buffer = buffer.slice(nl + sepLen)
      handleLine(line)
    }
  }
  // flush what is left (a trailing line without terminator, or a held-back \r)
  for (const line of buffer.split(/\r\n|\r|\n/)) if (line) handleLine(line)
  dispatch()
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
