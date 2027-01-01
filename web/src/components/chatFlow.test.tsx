// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { Chat, Status } from '../api/types'
import { useChats } from '../state/chats'
import { QUEUE_KEY, dropQueued, enqueue, queued, resetQueue } from '../state/queue'
import { ChatView } from './ChatView'
import { ToastProvider } from './ui'

/* Working in a chat against a small fake server: waiting messages, side questions, condensing, marked text,
   questions with buttons, another model. */

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<typeof import('../state/studio')>()), useStudio: () => studio.value }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

type Call = { method: string; path: string; body: Record<string, unknown> | null }
let calls: Call[]
let routes: { method: string; path: RegExp; reply: (call: Call) => Response | Promise<Response> }[]
let host: HTMLDivElement
let root: Root
let chat: Chat
let current: ReturnType<typeof useChats>
const newChat = vi.fn(() => current.newChat())

const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'content-type': 'application/json' } })
const on = (method: string, path: RegExp, reply: (call: Call) => Response | Promise<Response>) => routes.unshift({ method, path, reply })
const sent = (path: RegExp) => calls.filter((c) => c.method === 'POST' && path.test(c.path))
const Q = (id: string, content: string, more = {}) => ({ id, role: 'user', content, ...more })
const A = (id: string, content: string, more = {}) => ({ id, role: 'assistant', content, ...more })
const CHAT = (messages: unknown[], more = {}): Chat => ({ id: 'c1', title: 'Contracts', updated_at: '2026-12-20T08:00:00Z', messages, ...more }) as unknown as Chat

/** A stream the test writes itself. */
function stream(path: RegExp) {
  const open: { event: (name: string, data: unknown) => Promise<void>; end: () => Promise<void> }[] = []
  on('POST', path, () => {
    let n = 0
    let ctrl!: ReadableStreamDefaultController
    const body = new ReadableStream({ start: (c) => { ctrl = c } })
    open.push({
      event: async (name, data) => {
        ctrl.enqueue(new TextEncoder().encode(`id: r${open.length}-${++n}\nevent: ${name}\ndata: ${JSON.stringify(data)}\n\n`))
        await settle()
      },
      end: async () => { ctrl.close(); await settle() },
    })
    return new Response(body, { headers: { 'content-type': 'text/event-stream' } })
  })
  return open
}

function View() {
  current = useChats(true, 'c1')
  return (
    <ToastProvider>
      <ChatView chats={current} active onOpenDrawer={() => {}} drawerOpen={false} showMenuButton={false} onUsePrompt={() => {}} onNewChat={newChat} composerFocus={0} incoming={null} />
    </ToastProvider>
  )
}
const settle = () => act(async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setTimeout(r, 5)) })
const open = async () => { act(() => root.render(<View />)); await settle() }
const $ = <T extends HTMLElement>(sel: string) => host.querySelector<T>(sel)
const field = () => $<HTMLTextAreaElement>('#composer-input')!
function type(el: HTMLTextAreaElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const named = (name: string | RegExp) => [...document.querySelectorAll<HTMLButtonElement>('button')].find((b) => {
  const is = (b.querySelector('.menu__label')?.textContent ?? b.getAttribute('aria-label') ?? b.textContent ?? '').trim()
  return typeof name === 'string' ? is === name : name.test(is)
})
async function click(name: string | RegExp) {
  const b = named(name)
  if (!b) throw new Error(`no button ${name}`)
  act(() => b.click())
  await settle()
}
const key = async (el: HTMLElement, k: string, init: KeyboardEventInit = {}) => {
  act(() => void el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...init })))
  await settle()
}
const write = async (text: string, init: KeyboardEventInit = {}) => { type(field(), text); await key(field(), 'Enter', init) }
const waiting = () => [...host.querySelectorAll('.flow-queue__text')].map((e) => e.textContent)
const questions = () => [...host.querySelectorAll('.msg--user .msg__bubble')].map((e) => e.textContent)
const done = (id: string, text: string) => ['done', { message: A(id, text), stats: {} }] as const

beforeEach(() => {
  localStorage.clear()
  resetQueue()
  newChat.mockClear()
  calls = []
  routes = []
  chat = CHAT([Q('q1', 'First'), A('a1', 'One'), Q('q2', 'Second'), A('a2', 'Two')])
  studio.value = {
    connection: 'live', runPromptHelper: () => {}, helper: { target: 'chat', running: false, phase: 'idle', note: null, error: null },
    chatHelper: null, cancelPromptHelper: () => {}, dismissHelperResult: () => {}, jobs: [], images: [], view: { projekt: null }, setView: () => {},
    status: { llm: { state: 'ready' } } as unknown as Status,
  }
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  Element.prototype.scrollTo = () => {}
  Element.prototype.scrollIntoView = () => {}
  Range.prototype.getBoundingClientRect = () => ({ top: 10, bottom: 30, left: 10, right: 90, width: 80, height: 20 }) as DOMRect
  vi.stubGlobal('CSS', { escape: (s: string) => s })
  vi.stubGlobal('fetch', async (input: string, init: RequestInit = {}) => {
    const call: Call = { method: (init.method ?? 'GET').toUpperCase(), path: String(input), body: typeof init.body === 'string' ? JSON.parse(init.body) : null }
    calls.push(call)
    const route = routes.find((r) => r.method === call.method && r.path.test(call.path))
    return route ? route.reply(call) : json({ detail: `no fake for ${call.method} ${call.path}` }, 500)
  })
  on('GET', /^\/api\/chats$/, () => json([{ id: 'c1', title: 'Contracts', updated_at: '2026-12-20T08:00:00Z' }]))
  on('GET', /^\/api\/chats\/c1$/, () => json(chat))
  on('GET', /^\/api\/personas$/, () => json({ personas: [] }))
  on('GET', /^\/api\/projekte/, () => json({ projekte: [] }))
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

describe('messages that wait', () => {
  it('go out one after another once the answer is finished', async () => {
    const answers = stream(/c1\/messages$/)
    await open()
    await write('Third')
    await write('Fourth')
    await write('Fifth')
    expect(waiting()).toEqual(['Fourth', 'Fifth'])
    expect($('.flow-queue__head')!.textContent).toContain('They go out one after another')
    expect(field().value).toBe('')
    expect(sent(/messages$/)).toHaveLength(1)
    await answers[0].event(...done('a3', 'Three'))
    await answers[0].end()
    expect(sent(/messages$/).map((c) => c.body?.content)).toEqual(['Third', 'Fourth'])
    expect(waiting()).toEqual(['Fifth'])
    expect($('.flow-queue__head')!.textContent).toBe('Goes out as soon as the current answer is finished.')
    expect(localStorage.getItem(QUEUE_KEY)).toContain('Fifth')
    await answers[1].event(...done('a4', 'Four'))
    await answers[1].end()
    expect(waiting()).toEqual([])
    expect(questions().slice(2)).toEqual(['Third', 'Fourth', 'Fifth'])
    expect(localStorage.getItem(QUEUE_KEY)).toBeNull()
  })

  it('stay after Stop until the person goes on', async () => {
    const answers = stream(/c1\/messages$/)
    on('POST', /c1\/stop$/, () => json({ stopped: true }))
    await open()
    await write('Third')
    await write('Fourth')
    await click('Stop answer')
    await answers[0].event('done', { message: A('a3', 'Thr', { stopped: true }), stats: {} })
    await answers[0].end()
    expect(waiting()).toEqual(['Fourth'])
    expect($('.flow-queue__head')!.textContent).toContain('because you stopped the answer')
    await click('Go on sending')
    expect(sent(/messages$/).at(-1)!.body?.content).toBe('Fourth')
  })

  it('“send now” stops the answer and goes first', async () => {
    const answers = stream(/c1\/messages$/)
    on('POST', /c1\/stop$/, () => json({ stopped: true }))
    await open()
    await write('Third')
    await write('Fourth')
    await write('No, this instead', { ctrlKey: true })
    expect(sent(/stop$/)).toHaveLength(1)
    await answers[0].event('done', { message: A('a3', 'Thr', { stopped: true }), stats: {} })
    await answers[0].end()
    expect(sent(/messages$/).at(-1)!.body?.content).toBe('No, this instead')
    expect(waiting()).toEqual(['Fourth'])
  })

  it('come back when the server refuses one, and can be changed and removed', async () => {
    const answers = stream(/c1\/messages$/)
    await open()
    await write('Third')
    await write('Fourth')
    routes.unshift({ method: 'POST', path: /c1\/messages$/, reply: () => json({ detail: 'This chat is full.' }, 409) })
    await answers[0].event(...done('a3', 'Three'))
    await answers[0].end()
    expect(waiting()).toEqual(['Fourth'])
    expect($('.flow-queue__head')!.textContent).toContain('This chat is full.')
    await click('Edit the message')
    type($<HTMLTextAreaElement>('.flow-queue__edit textarea')!, 'Fourth, shorter')
    await key($('.flow-queue__edit textarea')!, 'Enter')
    expect(waiting()).toEqual(['Fourth, shorter'])
    await click('Remove the message')
    expect($('.flow-queue')).toBeNull()
  })

  it('wait after a reload until the person says so', async () => {
    localStorage.setItem(QUEUE_KEY, JSON.stringify({ c1: [{ id: 'x', text: 'From before', mode: {} }] }))
    await open()
    expect($('.flow-queue__head')!.textContent).toContain('since the page was loaded again')
    expect(sent(/messages$/)).toHaveLength(0)
  })
})

describe('messages that wait, when something else happens', () => {
  const other = () => on('GET', /^\/api\/chats\/c2$/, () => json({ ...CHAT([Q('q9', 'Other'), A('a9', 'Nine')]), id: 'c2' }))
  const pencil = (row: number) => act(async () => { host.querySelectorAll<HTMLElement>('.flow-queue__item')[row].querySelector<HTMLElement>('[aria-label="Edit the message"]')!.click() })
  const edit = () => $<HTMLTextAreaElement>('.flow-queue__edit textarea')!

  it('go out with what was written, also after the pencil of another one or another chat', async () => {
    const answers = stream(/c1\/messages$/)
    other()
    await open()
    for (const text of ['Third', 'Fourth', 'Fifth', 'Sixth']) await write(text)
    await pencil(0)
    type(edit(), 'Fourth, new')
    await pencil(1)
    type(edit(), 'Fifth, new')
    await key(edit(), 'Escape')
    await pencil(2)
    type(edit(), 'Sixth, new')
    act(() => current.selectChat('c2'))
    await settle()
    for (const n of [0, 1, 2]) {
      await answers[n].event(...done(`a${n + 3}`, 'Done'))
      await answers[n].end()
    }
    expect(sent(/messages$/).map((c) => c.body?.content)).toEqual(['Third', 'Fourth, new', 'Fifth', 'Sixth, new'])
  })

  it('say why one could not be sent, whatever the error was', async () => {
    localStorage.setItem(QUEUE_KEY, JSON.stringify({ c1: [{ id: 'x', text: 'From before', mode: {} }] }))
    let refuse!: (r: Response) => void
    on('POST', /c1\/messages$/, () => new Promise<Response>((r) => { refuse = r }))
    await open()
    await click('Go on sending')
    refuse(json({ detail: 'A document is gone.' }, 404))
    await settle()
    expect(waiting()).toEqual(['From before'])
    expect($('.flow-queue__head')!.textContent).toContain('A document is gone.')
  })

  it('wait in a new chat as well while another chat is answered', async () => {
    const [answers, own] = [stream(/c1\/messages$/), stream(/c9\/messages$/)]
    on('POST', /^\/api\/chats$/, () => json({ detail: 'No.' }, 500))
    await open()
    await write('Third')
    act(() => current.newChat())
    await settle()
    await write('A new topic')
    // the server refused the chat: nothing is lost
    expect(field().value).toBe('A new topic')
    expect(host.textContent).toContain('No.')
    on('POST', /^\/api\/chats$/, () => json({ ...CHAT([]), id: 'c9' }))
    on('GET', /^\/api\/chats$/, () => json(['c1', 'c9'].map((id) => ({ id, title: 'New chat', updated_at: '2026-12-20T08:00:00Z' }))))
    await key(field(), 'Enter')
    expect(waiting()).toEqual(['A new topic'])
    expect(current.activeId).toBe('c9')
    expect(field().value).toBe('')
    expect($('.start__tile')).toBeNull()
    expect(named('Send now')).toBeUndefined() // it would stop an answer nobody sees here
    await write('And one more')
    await click('Remove the message')
    await answers[0].event(...done('a3', 'Three'))
    await answers[0].end()
    expect(sent(/messages$/).map((c) => [c.path.slice(11, 13), c.body?.content])).toEqual([['c1', 'Third'], ['c9', 'And one more']])
    await own[0].event(...done('a9', 'Nine'))
    await own[0].end()
    expect(questions()).toEqual(['And one more'])
    expect(sent(/^\/api\/chats$/)).toHaveLength(2)
  })

  it('leave no empty chat behind when the first one is taken back', async () => {
    stream(/c1\/messages$/)
    on('GET', /^\/api\/personas$/, () => json({ personas: [{ id: 'tax', name: 'Taxes', prompt: 'x', thinking: true, profile: 'praezise' }] }))
    on('POST', /^\/api\/chats$/, () => json({ ...CHAT([]), id: 'c9', persona_id: 'tax', persona_style: { thinking_level: 'short', profile: 'praezise' } }))
    on('DELETE', /c9\?unsent=true$/, () => json({ persona_id: 'tax', persona_style: { thinking_level: 'short', profile: 'praezise' }, changed: { thinking_level: 'short' }, manner: 'learn', connections: [] }))
    await open()
    await write('Third')
    act(() => current.newChat())
    await settle()
    await write('A new topic')
    on('GET', /^\/api\/chats$/, () => json(['c1', 'c9'].map((id) => ({ id, title: 'New chat', updated_at: '2026-12-20T08:00:00Z' }))))
    await act(async () => { await current.reloadChats() })
    expect(current.chats.map((c) => c.id)).toContain('c9')
    type(field(), 'Or rather this')
    await click('Remove the message')
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(1)
    expect([current.activeId, current.chats.map((c) => c.id)]).toEqual([null, ['c1']])
    expect($('.start__tile')).not.toBeNull()
    // what was chosen and typed there is still there
    expect([field().value, current.persona, $('.chip--thinking')!.getAttribute('aria-label'), current.manner]).toEqual(['Or rather this', 'tax', 'Think: Short', 'learn'])
    expect(sent(/messages$/)).toHaveLength(1)
  })

  it('a chat in which something was said stays when one is taken back', async () => {
    stream(/c1\/messages$/)
    await open()
    await write('Third')
    await write('Fourth')
    await click('Remove the message')
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(0)
    expect(current.activeId).toBe('c1')
  })

  it('name their files, so that the server keeps them', () => {
    const files = () => localStorage.getItem('studio.text.queue.documents.chat.c1')
    enqueue('c1', 'Read this', { documents: [{ id: 'd1', name: 'contract.pdf' }] } as Parameters<typeof enqueue>[2])
    enqueue('c1', 'And this', {})
    expect(files()).toBe('[{"id":"d1"}]')
    dropQueued('c1', queued('c1')[0].id)
    expect(files()).toBeNull()
  })

  it('are in one place only when the browser’s store is full', () => {
    enqueue('c1', 'One', {})
    const set = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new DOMException('full', 'QuotaExceededError') })
    enqueue('c1', 'Two', {})
    set.mockRestore()
    expect(queued('c1').map((q) => q.text)).toEqual(['One', 'Two'])
    expect(localStorage.getItem(QUEUE_KEY)).toBeNull()
  })

  it('still wait after Stop when “send now” had ended an answer of another window', async () => {
    chat = CHAT([Q('q1', 'First')], { generating: true })
    on('GET', /^\/api\/chats\/c1$/, () => json(chat))
    on('GET', /c1\/stream/, () => new Response(new ReadableStream(), { headers: { 'content-type': 'text/event-stream' } }))
    on('POST', /c1\/stop$/, () => { chat = CHAT([Q('q1', 'First'), A('a1', 'On')]); return json({ stopped: true }) })
    const answers = stream(/c1\/messages$/)
    await open()
    await write('Second')
    await click('Send now')
    expect(sent(/messages$/).map((c) => c.body?.content)).toEqual(['Second'])
    await write('Third')
    await click('Stop answer')
    await answers[0].event('done', { message: A('a2', 'Tw', { stopped: true }), stats: {} })
    await answers[0].end()
    expect(waiting()).toEqual(['Third'])
    expect($('.flow-queue__head')!.textContent).toContain('because you stopped the answer')
  })
})

describe('a side question', () => {
  it('starts when the one in another chat is done, and stops only its own', async () => {
    const asides = stream(/\/aside$/)
    on('GET', /^\/api\/chats\/c2$/, () => json({ ...CHAT([Q('q9', 'Other'), A('a9', 'Nine')]), id: 'c2' }))
    const ask = async (text: string) => {
      await key(document.body, 'y', { ctrlKey: true, shiftKey: true })
      type($<HTMLTextAreaElement>('.aside__form textarea')!, text)
      await key($('.aside__form textarea')!, 'Enter')
    }
    await open()
    await ask('In the first?')
    act(() => current.selectChat('c2'))
    await settle()
    await ask('Not this one')
    await click('Stop')
    await ask('In the second?')
    expect(sent(/aside$/)).toHaveLength(1)
    await asides[0].event('token', { text: 'Yes.' })
    await asides[0].end()
    expect(sent(/aside$/).map((c) => [c.path, c.body?.question])).toEqual([['/api/chats/c1/aside', 'In the first?'], ['/api/chats/c2/aside', 'In the second?']])
    act(() => current.selectChat('c1'))
    await settle()
    expect($('.aside__turns')!.textContent).toContain('Yes.')
  })

  it('is answered beside the chat, and goes on with what was said', async () => {
    const asides = stream(/c1\/aside$/)
    await open()
    await key(document.body, 'y', { ctrlKey: true, shiftKey: true })
    const box = () => $<HTMLTextAreaElement>('.aside__form textarea')!
    type(box(), 'Is it open on Sunday?')
    await key(box(), 'Enter')
    expect(sent(/aside$/)[0].body).toMatchObject({ question: 'Is it open on Sunday?', earlier: [] })
    await asides[0].event('token', { text: 'Yes, it is.' })
    await asides[0].event('done', { text: 'Yes, it is.' })
    await asides[0].end()
    expect($('.aside__turns')!.textContent).toContain('Yes, it is.')
    expect(questions()).toEqual(['First', 'Second'])
    type(box(), 'And on Monday?')
    await key(box(), 'Enter')
    expect(sent(/aside$/)[1].body).toMatchObject({ earlier: [{ question: 'Is it open on Sunday?', answer: 'Yes, it is.' }] })
    await click('Close the side question')
    expect($('.aside')).toBeNull()
  })

  it('waits for the running answer and goes out before the next message', async () => {
    const answers = stream(/c1\/messages$/)
    const asides = stream(/c1\/aside$/)
    await open()
    await write('Third')
    await write('Fourth')
    await key(document.body, 'y', { ctrlKey: true, shiftKey: true })
    type($<HTMLTextAreaElement>('.aside__form textarea')!, 'Quick one?')
    await key($('.aside__form textarea')!, 'Enter')
    expect(sent(/aside$/)).toHaveLength(0)
    await answers[0].event(...done('a3', 'Three'))
    await answers[0].end()
    expect(sent(/aside$/)).toHaveLength(1)
    expect(sent(/messages$/)).toHaveLength(1)
    await asides[0].event('token', { text: 'Sure.' })
    await asides[0].end()
    expect(sent(/messages$/)).toHaveLength(2)
  })
})

const mark = async (el: Element) => {
  getSelection()!.selectAllChildren(el)
  act(() => void document.dispatchEvent(new Event('selectionchange')))
  await act(async () => { await new Promise((r) => setTimeout(r, 200)) })
}

describe('a new chat with a quote', () => {
  const made = () => sent(/^\/api\/chats$/).map((c) => c.body)
  const start = async () => {
    await open()
    await mark([...host.querySelectorAll('.msg--ai .md')].at(-1)!)
    await click('Own chat')
    expect(field().value).toBe('> Two\n\n')
  }
  it('says where the quote is from, also on the second try: text of others stays marked', async () => {
    stream(/c9\/messages$/)
    await start()
    on('POST', /^\/api\/chats$/, () => json({ detail: 'No.' }, 500))
    await key(field(), 'Enter')
    expect(field().value).toBe('> Two')
    on('POST', /^\/api\/chats$/, () => json({ ...CHAT([]), id: 'c9' }))
    await key(field(), 'Enter')
    expect(made()).toEqual([{ quoted_from: ['c1'] }, { quoted_from: ['c1'] }])
    // and the next new chat starts without it
    act(() => current.newChat())
    await settle()
    expect(localStorage.getItem('studio.text.from.chat.new')).toBeNull()
  })
  it('keeps the mark while the field is empty, until a message went out', async () => {
    const answers = stream(/c9\/messages$/)
    on('POST', /^\/api\/chats$/, () => json({ ...CHAT([]), id: 'c9' }))
    await start()
    type(field(), '')
    await settle()
    type(field(), '> Two')  // Undo
    await settle()
    await key(field(), 'Enter')
    await answers[0].event(...done('a9', 'Nine'))
    await answers[0].end()
    act(() => current.newChat())
    await settle()
    await write('My own words')
    expect(made()).toEqual([{ quoted_from: ['c1'] }, {}])
  })
  it('comes back from the prompt helper with its mark', async () => {
    stream(/c9\/messages$/)
    on('POST', /^\/api\/chats$/, () => json({ ...CHAT([]), id: 'c9' }))
    let end!: (done: boolean) => void
    studio.value.runPromptHelper = () => new Promise<boolean>((resolve) => { end = resolve })
    await start()
    await click('Add')
    await click('Templates and skills')
    await click('Have an image description written')
    expect(field().value).toBe('')
    localStorage.clear()  // whatever another window does meanwhile
    act(() => current.selectChat('c1'))
    await settle()
    await act(async () => end(false))
    act(() => current.newChat())
    await settle()
    expect(field().value).toBe('> Two')
    await key(field(), 'Enter')
    expect(made()).toEqual([{ quoted_from: ['c1'] }])
  })
})

describe('marked text', () => {
  it('can be quoted, asked about, and taken to a chat of its own', async () => {
    await open()
    const answer = [...host.querySelectorAll('.msg--ai .md')].at(-1)!
    await mark(answer)
    await click('Quote')
    expect(field().value).toBe('> Two\n\n')
    await mark(answer)
    await click('Ask about it')
    expect($('.aside__about-text')!.textContent).toBe('Two')
    await mark(answer)
    await click('Own chat')
    expect(newChat).toHaveBeenCalled()
    expect(field().value).toBe('> Two\n\n')
    expect(document.querySelector('.mark-bar')).toBeNull()
  })
})

describe('what was typed', () => {
  it('stays where it is when a summary for a new chat is ready later', async () => {
    const runs = stream(/c1\/summarize$/)
    on('GET', /^\/api\/chats\/c[23]$/, (c) => json({ ...CHAT([Q('q9', 'Other'), A('a9', 'Nine')]), id: c.path.slice(-2) }))
    await open()
    await click('Chat actions')
    await click('Summarize')
    await click('Go on in a new chat')
    act(() => current.selectChat('c2'))
    await settle()
    type(field(), 'Half a sen')
    await runs[0].event('done', { chat: { id: 'c3', title: 'Contracts, go on' } })
    await runs[0].end()
    expect(current.activeId).toBe('c2')
    expect(field().value).toBe('Half a sen')
    await click('Open')
    expect(current.activeId).toBe('c3')
  })

  it('comes back when the image description did not work out', async () => {
    let end!: (written: boolean) => void
    studio.value.runPromptHelper = () => new Promise<boolean>((r) => { end = r })
    await open()
    type(field(), 'A harbor')
    await click('Add')
    await click('Templates and skills')
    await click('Have an image description written')
    expect(field().value).toBe('')
    type(field(), 'meanwhile')
    await act(async () => end(false))
    expect(field().value).toBe('A harbor\nmeanwhile')
  })
})

describe('condensing', () => {
  it('replaces the messages for the model only, and can be undone', async () => {
    const part = { id: 'k1', first: 'q1', last: 'a1', text: 'They talked about **one**.', auto: false, messages: 2, saved: 1200 }
    const runs = stream(/c1\/condense$/)
    on('DELETE', /c1\/condensed\/k1$/, () => { chat = { ...chat, condensed: [] }; return json({ condensed: [], context: {} }) })
    await open()
    act(() => named('More for this answer')!.click())
    await settle()
    await click('Summarize')
    await click('Summarize up to here')
    expect(sent(/condense$/)[0].body).toEqual({ last: 'a1' })
    await runs[0].event('token', { text: 'They talked' })
    expect($('.helper-card__text')!.textContent).toContain('They talked')
    chat = { ...chat, condensed: [part] }
    await runs[0].event('done', { condensed: [part] })
    await runs[0].end()
    expect(questions()).toEqual(['First', 'Second'])
    expect(host.querySelectorAll('.is-condensed')).toHaveLength(2)
    expect($('.condensed')!.textContent).toContain('2 messages summarized')
    await click('Show the short version')
    expect($('.condensed strong + *, .condensed .md strong')!.textContent).toBe('one')
    await click('Undo')
    expect($('.condensed')).toBeNull()
  })

  it('a full chat still takes a question when Studio makes room itself', async () => {
    chat = { ...chat, context: { tokens: 70_000, limit: 65_536, warn_at: 49_000, condenses: true } } as Chat
    const answers = stream(/c1\/messages$/)
    await open()
    expect($('.long-note')!.textContent).toContain('summarizes its older part with your next message')
    await write('Third')
    await answers[0].event('condense', { state: 'running', messages: 2 })
    expect($('.msg-status')!.textContent).toContain('Summarizing the older part')
    await answers[0].event('condense', { state: 'done', condensed: [{ id: 'k1', first: 'q1', last: 'a1', text: 'Short', auto: true, messages: 2, saved: 900 }] })
    expect($('.condensed')!.textContent).toContain('to make room')
  })
})

describe('a question with buttons', () => {
  const block = '```choice\n{"question": "How do you get there?", "options": ["By train", "By car"]}\n```'
  const bare = block.split('\n')[1]
  it.each([
    ['as asked for', block],
    ['in a json block', block.replace('choice', 'json')],
    ['as bare JSON', bare],
  ])('one click answers, and the choice stays visible (%s)', async (_how, asked) => {
    chat = CHAT([Q('q1', 'First'), A('a1', `It depends.\n\n${asked}`)])
    const answers = stream(/c1\/messages$/)
    await open()
    type(field(), 'my draft')
    await click('By train')
    expect(sent(/messages$/)[0].body?.content).toBe('By train')
    expect(field().value).toBe('my draft')
    expect(named('By car')!.disabled).toBe(true)
    expect(named('By train')!.getAttribute('aria-pressed')).toBe('true')
    await answers[0].end()
  })
  it('JSON in your own message gets no buttons', async () => {
    chat = CHAT([Q('q1', bare), A('a1', 'What is that?')])
    await open()
    expect(named('By train')).toBeFalsy()
    expect(host.textContent).toContain('"options"')
  })
  it('half a question is not shown', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'It depends.\n\n```choice\n{"que', { stopped: true })])
    await open()
    expect($('.msg--ai .md')!.textContent!.trim()).toBe('It depends.')
  })
})

describe('another model', () => {
  it('answers once in place of the chosen one', async () => {
    const model = (id: string, name: string, more = {}) => ({ id, name, roles: ['chat'], verified: true, supported: true, state: 'installed', requires: [], ...more })
    on('GET', /^\/api\/models/, () => json({ models: [model('a', 'Qwen'), model('b', 'Gemma'), model('c', 'Gone', { state: 'not_installed' })], active: { chat: 'a' } }))
    stream(/c1\/regenerate$/)
    await open()
    await click('Answer again')
    expect([...document.querySelectorAll('.menu .menu__label')].map((e) => e.textContent)).toEqual(['With the same model', 'With Gemma'])
    await click('With Gemma')
    expect(sent(/regenerate$/)[0].body).toMatchObject({ model: 'b' })
  })
})
