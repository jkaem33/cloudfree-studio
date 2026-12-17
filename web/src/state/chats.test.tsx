// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { useChats, type ChatsApi } from './chats'

/* ---- a tiny fake Studio server behind fetch ------------------------------------------- */

interface Live {
  push: (text: string) => void
  close: () => void
  fail: () => void
}

function liveSse(): { res: Response; live: Live } {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c
    },
  })
  const enc = new TextEncoder()
  return {
    res: new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } }),
    live: {
      push: (t) => ctrl.enqueue(enc.encode(t)),
      close: () => ctrl.close(),
      fail: () => ctrl.error(new TypeError('network error')),
    },
  }
}

const ev = (event: string, data: unknown, id?: string) =>
  `${id ? `id: ${id}\r\n` : ''}event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`

const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { 'content-type': 'application/json' } })

type Handler = (path: string, init: RequestInit) => Response | Promise<Response>

function fakeServer() {
  const routes: Array<{ method: string; match: (p: string) => boolean; handle: Handler }> = []
  const calls: string[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const path = String(input)
    const method = (init.method ?? 'GET').toUpperCase()
    calls.push(`${method} ${path}`)
    const r = routes.find((x) => x.method === method && x.match(path))
    if (!r) return json({ detail: `kein Fake für ${method} ${path}` }, 500)
    return r.handle(path, init)
  })
  vi.stubGlobal('fetch', fetchMock)
  const on = (method: string, path: string | RegExp, handle: Handler) => {
    routes.unshift({ method, match: (p) => (typeof path === 'string' ? p === path : path.test(p)), handle })
  }
  return { on, calls }
}

/* ---- mount the hook -------------------------------------------------------------------- */

function mount(initial?: string | null) {
  const box: { api: ChatsApi | null; renders: number } = { api: null, renders: 0 }
  function Probe() {
    box.api = useChats(true, initial)
    box.renders++
    return null
  }
  const root = createRoot(document.createElement('div'))
  inAct(() => root.render(<Probe />))
  return {
    box,
    get api() {
      return box.api!
    },
    unmount: () => inAct(() => root.unmount()),
  }
}

/** act() for mounting/unmounting; the streaming itself runs outside act, like in the browser. */
function inAct(fn: () => void) {
  const g = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  g.IS_REACT_ACT_ENVIRONMENT = true
  try {
    act(fn)
  } finally {
    g.IS_REACT_ACT_ENVIRONMENT = false
  }
}

const lastMessage = (api: ChatsApi) => api.active?.messages[api.active.messages.length - 1]

beforeEach(() => {
  localStorage.clear()
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = false
})

afterEach(() => {
  vi.unstubAllGlobals()
})

const NEW_CHAT = { id: 'c1', title: 'Neuer Chat', updated_at: '2026-12-16T08:00:00.000Z', messages: [] }

describe('useChats: answer stream', () => {
  it('writes streamed tokens at most once per frame, not once per token', async () => {
    const srv = fakeServer()
    srv.on('GET', '/api/chats', () => json([]))
    srv.on('POST', '/api/chats', () => json(NEW_CHAT, 201))
    const { res, live } = liveSse()
    srv.on('POST', '/api/chats/c1/messages', () => res)
    const view = mount(null)
    await vi.waitFor(() => expect(view.api.chatsLoaded).toBe(true))

    const sent = view.api.send('Erzähl was')
    await vi.waitFor(() => expect(view.api.stream?.chatId).toBe('c1'))
    live.push(ev('loading', { model: 'Qwen3.6' }, 'r1-1'))
    await vi.waitFor(() => expect(view.api.stream?.phase).toBe('loading'))
    const before = view.box.renders
    // 80 tokens, each in its own network chunk and task, faster than the screen refreshes
    // (Qwen writes ~50 tokens/s, a burst after waking even faster)
    const words = Array.from({ length: 80 }, (_, i) => `w${i} `)
    const started = performance.now()
    for (let i = 0; i < words.length; i++) {
      live.push(ev('token', { text: words[i] }, `r1-${i + 2}`))
      await new Promise((r) => setTimeout(r, 1))
    }
    const frames = Math.ceil((performance.now() - started) / 16) + 2
    await vi.waitFor(() => expect(lastMessage(view.api)?.content).toBe(words.join('')))
    const renders = view.box.renders - before
    expect(renders).toBeLessThanOrEqual(frames + 2) // about one per frame …
    expect(renders).toBeLessThan(words.length / 2) // … and far from one per token
    expect(view.api.stream?.phase).toBe('writing')

    live.push(ev('done', { stats: { tokens: 80, tokens_per_second: 50, seconds: 1.6 }, message: { id: 'a1' } }, 'r1-82'))
    live.close()
    await expect(sent).resolves.toBe(true)
    await vi.waitFor(() => expect(view.api.stream).toBeNull())
    const m = lastMessage(view.api)!
    expect(m.pending).toBe(false)
    expect(m.id).toBe('a1')
    expect(m.stats?.tokens).toBe(80)
    expect(view.api.stream).toBeNull()
    view.unmount()
  })

  it('resumes a dropped stream with ?run=…&after=n, without gaps or doubles', async () => {
    const srv = fakeServer()
    srv.on('GET', '/api/chats', () => json([]))
    srv.on('POST', '/api/chats', () => json(NEW_CHAT, 201))
    const first = liveSse()
    srv.on('POST', '/api/chats/c1/messages', () => first.res)
    const second = liveSse()
    srv.on('GET', /^\/api\/chats\/c1\/stream\?/, () => second.res)
    const view = mount(null)
    await vi.waitFor(() => expect(view.api.chatsLoaded).toBe(true))

    const sent = view.api.send('Hallo')
    await vi.waitFor(() => expect(view.api.stream?.chatId).toBe('c1'))
    first.live.push(ev('thinking', { text: 'Hm. ' }, 'abc-1') + ev('token', { text: 'Eins ' }, 'abc-2') + ev('token', { text: 'zwei ' }, 'abc-3'))
    await vi.waitFor(() => expect(lastMessage(view.api)?.content).toBe('Eins zwei '))
    first.live.fail() // the Mac falls asleep, the connection drops

    await vi.waitFor(() => expect(srv.calls).toContain('GET /api/chats/c1/stream?after=3&run=abc'))
    // the stream state survives the drop: Stop stays available
    expect(view.api.stream?.chatId).toBe('c1')
    // the server sends one event twice (overlap) – it must not show twice
    second.live.push(ev('token', { text: 'zwei ' }, 'abc-3') + ev('token', { text: 'drei' }, 'abc-4'))
    second.live.push(ev('done', { stats: { tokens: 3 }, message: { id: 'a9' } }, 'abc-5'))
    second.live.close()
    await expect(sent).resolves.toBe(true)
    await vi.waitFor(() => expect(lastMessage(view.api)?.content).toBe('Eins zwei drei'))
    const m = lastMessage(view.api)!
    expect(m.thinking).toBe('Hm. ')
    expect(m.pending).toBe(false)
    expect(m.note ?? null).toBeNull()
    expect(view.api.active?.remote).toBe(false)
    view.unmount()
  })

  it('loads the saved answer when the server no longer knows the run (404)', async () => {
    const srv = fakeServer()
    srv.on('GET', '/api/chats', () => json([]))
    srv.on('POST', '/api/chats', () => json(NEW_CHAT, 201))
    const first = liveSse()
    srv.on('POST', '/api/chats/c1/messages', () => first.res)
    srv.on('GET', /^\/api\/chats\/c1\/stream\?/, () => json({ detail: 'In diesem Chat entsteht gerade keine Antwort.' }, 404))
    srv.on('GET', '/api/chats/c1', () =>
      json({
        ...NEW_CHAT,
        generating: false,
        messages: [
          { id: 'u1', role: 'user', content: 'Hallo' },
          { id: 'a1', role: 'assistant', content: 'Eins zw', interrupted: true, error: 'Der Server wurde während der Antwort beendet.' },
        ],
      }),
    )
    const view = mount(null)
    await vi.waitFor(() => expect(view.api.chatsLoaded).toBe(true))
    const sent = view.api.send('Hallo')
    await vi.waitFor(() => expect(view.api.stream?.chatId).toBe('c1'))
    first.live.push(ev('token', { text: 'Eins ' }, 'abc-1'))
    await vi.waitFor(() => expect(lastMessage(view.api)?.content).toBe('Eins '))
    first.live.fail()
    await expect(sent).resolves.toBe(true)
    await vi.waitFor(() => expect(lastMessage(view.api)?.interrupted).toBe(true))
    expect(srv.calls.filter((c) => c.startsWith('GET /api/chats/c1/stream'))).toHaveLength(1)
    expect(view.api.active?.remote).toBe(false)
    view.unmount()
  })
})

describe('useChats: attach to an answer that is still being written', () => {
  it('follows the live text after a reload instead of polling', async () => {
    const srv = fakeServer()
    srv.on('GET', '/api/chats', () => json([{ id: 'c1', title: 'Gedicht', updated_at: NEW_CHAT.updated_at, generating: true }]))
    let generating = true
    srv.on('GET', '/api/chats/c1', () =>
      json({
        ...NEW_CHAT,
        title: 'Gedicht',
        generating,
        messages: generating
          ? [{ id: 'u1', role: 'user', content: 'Ein Gedicht bitte' }]
          : [
              { id: 'u1', role: 'user', content: 'Ein Gedicht bitte' },
              { id: 'a1', role: 'assistant', content: 'Rosen sind rot.', stats: { tokens: 4 } },
            ],
      }),
    )
    const attach = liveSse()
    srv.on('GET', '/api/chats/c1/stream?after=0', () => attach.res)
    const view = mount('c1')
    await vi.waitFor(() => expect(view.api.active?.remote).toBe(true))
    await vi.waitFor(() => expect(srv.calls).toContain('GET /api/chats/c1/stream?after=0'))

    attach.live.push(ev('token', { text: 'Rosen ' }, 'q-1') + ev('token', { text: 'sind ' }, 'q-2'))
    await vi.waitFor(() => expect(lastMessage(view.api)?.content).toBe('Rosen sind '))
    expect(lastMessage(view.api)?.pending).toBe(true)
    expect(view.api.stream).toBeNull() // someone else's stream: no local stream state

    generating = false
    attach.live.push(ev('token', { text: 'rot.' }, 'q-3') + ev('done', { stats: { tokens: 4 }, message: { id: 'a1' } }, 'q-4'))
    attach.live.close()
    await vi.waitFor(() => expect(view.api.active?.remote).toBe(false))
    const m = lastMessage(view.api)!
    expect(m.content).toBe('Rosen sind rot.')
    expect(m.pending).toBeFalsy()
    // one attach, no 3-second polling of the chat while the text streamed
    expect(srv.calls.filter((c) => c === 'GET /api/chats/c1').length).toBeLessThanOrEqual(2)
    view.unmount()
  })
})
