import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from './client'
import {
  SseParser,
  StreamDropError,
  chunkText,
  detailText,
  getStream,
  parseEventId,
  postStream,
  readSse,
  type SseEvent,
} from './sse'

function collect() {
  const events: SseEvent[] = []
  return { events, parser: new SseParser((ev) => events.push(ev)) }
}

/** A Response whose body we feed by hand (like a real network stream). */
function controlledResponse(status = 200) {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c
    },
  })
  const enc = new TextEncoder()
  const res = new Response(body, { status, headers: { 'content-type': 'text/event-stream' } })
  return {
    res,
    push: (text: string) => ctrl.enqueue(enc.encode(text)),
    close: () => ctrl.close(),
    fail: () => ctrl.error(new TypeError('network error')),
  }
}

const sse = (event: string, data: unknown, id?: string) =>
  `${id ? `id: ${id}\r\n` : ''}event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`

describe('SseParser', () => {
  it('parses events with ids, JSON data and comments', () => {
    const { events, parser } = collect()
    parser.feed(': ping\r\n\r\n')
    parser.feed(sse('token', { text: 'Hal' }, 'ab12-1'))
    parser.feed(sse('done', { stats: {} }, 'ab12-2'))
    expect(events).toEqual([
      { event: 'token', data: { text: 'Hal' }, id: 'ab12-1' },
      { event: 'done', data: { stats: {} }, id: 'ab12-2' },
    ])
  })

  it('handles any chunk split, including \\r\\n across two chunks', () => {
    const text = sse('token', { text: 'a\nb' }, 'r-1') + sse('token', { text: 'ü€' }, 'r-2') + ': ping\r\n\r\n' + sse('done', {}, 'r-3')
    const whole = collect()
    whole.parser.feed(text)
    whole.parser.end()
    for (let size = 1; size <= 7; size++) {
      const { events, parser } = collect()
      for (let i = 0; i < text.length; i += size) parser.feed(text.slice(i, i + size))
      parser.end()
      expect(events).toEqual(whole.events)
    }
    expect(whole.events.map((e) => e.id)).toEqual(['r-1', 'r-2', 'r-3'])
  })

  it('joins multi-line data, keeps plain text, defaults the event name', () => {
    const { events, parser } = collect()
    parser.feed('data: erste\ndata: zweite\n\n')
    parser.feed('event: note\ndata:ohne Leerzeichen\n\n')
    expect(events).toEqual([
      { event: 'message', data: 'erste\nzweite' },
      { event: 'note', data: 'ohne Leerzeichen' },
    ])
  })

  it('does not carry an id over to the next event', () => {
    const { events, parser } = collect()
    parser.feed('id: r-1\nevent: a\ndata: 1\n\nevent: b\ndata: 2\n\n')
    expect(events[0].id).toBe('r-1')
    expect(events[1].id).toBeUndefined()
  })

  it('ignores an event without data and flushes a last event without blank line at the end', () => {
    const { events, parser } = collect()
    parser.feed('event: leer\n\n')
    parser.feed('event: done\ndata: {"ok":true}')
    expect(events).toEqual([])
    parser.end()
    expect(events).toEqual([{ event: 'done', data: { ok: true } }])
  })
})

describe('parseEventId', () => {
  it('reads "<run>-<n>"', () => {
    expect(parseEventId('3f2a9c1b7d00-12')).toEqual({ run: '3f2a9c1b7d00', seq: 12 })
    expect(parseEventId('a-b-3')).toEqual({ run: 'a-b', seq: 3 })
  })
  it('rejects anything else', () => {
    for (const bad of [undefined, '', '12', '-3', 'abc-', 'abc-0', 'abc-1.5', 'abc-x']) expect(parseEventId(bad)).toBeNull()
  })
})

describe('readSse', () => {
  it('delivers events until the stream ends', async () => {
    const s = controlledResponse()
    const got: SseEvent[] = []
    const done = readSse(s.res, (ev) => got.push(ev), { idleMs: 0 })
    s.push(sse('token', { text: 'A' }, 'r-1'))
    s.push(sse('done', {}, 'r-2'))
    s.close()
    await done
    expect(got.map((e) => e.event)).toEqual(['token', 'done'])
  })

  it('turns a broken connection into StreamDropError', async () => {
    const s = controlledResponse()
    const got: SseEvent[] = []
    const done = readSse(s.res, (ev) => got.push(ev), { idleMs: 0 })
    s.push(sse('token', { text: 'A' }, 'r-1'))
    await new Promise((r) => setTimeout(r, 0))
    s.fail()
    await expect(done).rejects.toBeInstanceOf(StreamDropError)
    expect(got).toHaveLength(1)
  })

  it('gives up when nothing arrives for idleMs (Mac asleep, dead socket)', async () => {
    vi.useFakeTimers()
    try {
      const s = controlledResponse()
      const done = readSse(s.res, () => {}, { idleMs: 1000 })
      const check = expect(done).rejects.toBeInstanceOf(StreamDropError)
      s.push(': ping\n\n')
      await vi.advanceTimersByTimeAsync(900)
      s.push(': ping\n\n') // a ping resets the timer
      await vi.advanceTimersByTimeAsync(900)
      await vi.advanceTimersByTimeAsync(200)
      await check
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('postStream / getStream', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('POSTs JSON and asks for an event stream', async () => {
    const s = controlledResponse()
    const fetchMock = vi.fn(async () => s.res)
    vi.stubGlobal('fetch', fetchMock)
    const got: SseEvent[] = []
    const p = postStream('/api/chats/c1/messages', { content: 'Hi', thinking: false }, (ev) => got.push(ev))
    s.push(sse('done', { message: null }, 'r-1'))
    s.close()
    await p
    const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(path).toBe('/api/chats/c1/messages')
    expect(init.method).toBe('POST')
    expect(init.body).toBe('{"content":"Hi","thinking":false}')
    const headers = new Headers(init.headers)
    expect(headers.get('accept')).toBe('text/event-stream')
    expect(headers.get('content-type')).toBe('application/json')
    expect(got).toEqual([{ event: 'done', data: { message: null }, id: 'r-1' }])
  })

  it('GET resume: a 404 surfaces as ApiError with the server text', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: 'In diesem Chat entsteht gerade keine Antwort.' }), { status: 404 })),
    )
    const err = await getStream('/api/chats/c1/stream?after=3&run=r', () => {}).catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err.status).toBe(404)
    expect(err.message).toBe('In diesem Chat entsteht gerade keine Antwort.')
  })
})

describe('chunkText / detailText', () => {
  it('reads the text of token events under any common key', () => {
    expect(chunkText({ text: 'a' })).toBe('a')
    expect(chunkText({ delta: 'b' })).toBe('b')
    expect(chunkText('c')).toBe('c')
    expect(chunkText({ other: 1 })).toBe('')
    expect(chunkText(null)).toBe('')
  })
  it('reads an error detail or falls back', () => {
    expect(detailText({ detail: 'Kaputt' }, 'x')).toBe('Kaputt')
    expect(detailText({ reason: 'Wartet' }, 'x')).toBe('Wartet')
    expect(detailText({}, 'Ersatz')).toBe('Ersatz')
    expect(detailText('', 'Ersatz')).toBe('Ersatz')
  })
})
