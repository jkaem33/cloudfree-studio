// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { Chat, Status } from '../api/types'
import { chatDraft } from '../lib/drafts'
import { useOpenedFiles } from '../lib/openedFiles'
import { anyUnsaved } from '../lib/unsaved'
import { useChats } from '../state/chats'
import { CHAT_EVENT, RECOGNITION_EVENT } from '../state/studio'
import { ChatView } from './ChatView'
import { ToastProvider, copyText, setCopyOff } from './ui'

/* The whole chat view against a small fake server: what a person sees and keeps when something
   is refused, fails, or runs in another window. */

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({
  ...(await original<typeof import('../state/studio')>()),
  useStudio: () => studio.value,
}))

const dictation = vi.hoisted(() => ({ insert: (_: (now: string) => string) => {} }))
vi.mock('./Dictation', async (original) => ({
  ...(await original<typeof import('./Dictation')>()),
  DictateChip: ({ onInsert }: { onInsert: typeof dictation.insert }) => { dictation.insert = onInsert; return null },
}))

/** One entry each time the foot of an answer is drawn. */
const drawn = vi.hoisted(() => [] as (string | undefined)[])
vi.mock('./AnswerExtras', async (original) => {
  const real = await original<typeof import('./AnswerExtras')>()
  return { ...real, AnswerButtons: (props: Parameters<typeof real.AnswerButtons>[0]) => { drawn.push(props.m.id); return real.AnswerButtons(props) } }
})

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

type Call = { method: string; path: string; body: Record<string, unknown> | null }
type Reply = Response | Promise<Response>
let calls: Call[]
let routes: { method: string; path: RegExp; reply: (call: Call) => Reply }[]
let host: HTMLDivElement
let root: Root

const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { 'content-type': 'application/json' } })
const sse = (...events: [string, unknown][]) =>
  new Response(events.map(([name, data], i) => `id: r1-${i + 1}\nevent: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join(''), {
    headers: { 'content-type': 'text/event-stream' },
  })
const on = (method: string, path: RegExp, reply: (call: Call) => Reply) => routes.unshift({ method, path, reply })

const CHAT = (messages: unknown[], more = {}): Chat =>
  ({ id: 'c1', title: 'Contracts', updated_at: '2026-12-20T08:00:00Z', messages, ...more }) as unknown as Chat
const Q = (id: string, content: string, more = {}) => ({ id, role: 'user', content, ...more })
const A = (id: string, content: string, more = {}) => ({ id, role: 'assistant', content, ...more })
let chat: Chat

let current: ReturnType<typeof useChats>
// always the same, as in Shell (App.tsx)
const nothing = () => {}
const api = () => current
function View() {
  const chats = useChats(true, 'c1')
  current = chats
  return (
    <ToastProvider>
      <ChatView chats={chats} active onOpenDrawer={nothing} drawerOpen={false} showMenuButton={false}
        onUsePrompt={nothing} onNewChat={nothing} composerFocus={0} incoming={null} />
    </ToastProvider>
  )
}

const settle = () => act(async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setTimeout(r, 5)) })
async function open() {
  act(() => root.render(<View />))
  await settle()
}
const field = () => host.querySelector<HTMLTextAreaElement>('#composer-input')!
function type(el: HTMLTextAreaElement | HTMLInputElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const button = (name: string) =>
  [...document.querySelectorAll<HTMLButtonElement>('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent)?.trim() === name)
async function click(name: string) {
  const b = button(name)
  if (!b) throw new Error(`no button ${name}: ${[...document.querySelectorAll('button')].map((x) => x.getAttribute('aria-label') ?? x.textContent)}`)
  act(() => b.click())
  await settle()
}
const line = (label: string) => [...document.querySelectorAll<HTMLButtonElement>('[role^=menuitem]')].find((b) => b.querySelector('.menu__label')?.textContent === label)
/** Opens a menu and goes through its lines by their labels. */
async function choose(menu: string, ...labels: string[]) {
  await click(menu)
  for (const label of labels) {
    const b = line(label)
    if (!b) throw new Error(`no line ${label}: ${[...document.querySelectorAll('.menu__label')].map((x) => x.textContent)}`)
    act(() => b.click())
    await settle()
  }
}
async function send(text: string) {
  type(field(), text)
  await click('Send')
}
const sent = (path: RegExp) => calls.filter((c) => c.method === 'POST' && path.test(c.path))
const alerts = () => [...host.querySelectorAll('[role=alert]')].map((e) => e.textContent).join(' ')

beforeEach(() => {
  localStorage.clear()
  drawn.length = 0
  calls = []
  routes = []
  chat = CHAT([Q('q1', 'First'), A('a1', 'One'), Q('q2', 'Second'), A('a2', 'Two')])
  studio.value = {
    connection: 'live', runPromptHelper: () => {}, helper: { target: 'chat', running: false, phase: 'idle', note: null, error: null },
    chatHelper: null, cancelPromptHelper: () => {}, dismissHelperResult: () => {}, jobs: [], images: [], view: { projekt: null }, setView: () => {},
    status: { llm: { state: 'ready' }, leerlauf: { wissen: { available: true, folders: 2, files: 3, chunks: 9 } } } as unknown as Status,
  }
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  Element.prototype.scrollTo = () => {}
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
  on('GET', /^\/api\/wissen$/, () => json({ ordner: [{ id: 'f1', name: 'Contracts' }, { id: 'f2', name: 'Private' }] }))
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setCopyOff(false)
  vi.unstubAllGlobals()
})

it('files given to the Mac app one after another while it starts are all attached, once', async () => {
  function Started() {
    const chats = useChats(true, null)
    const openedFiles = useOpenedFiles(nothing)
    return (
      <ToastProvider>
        <ChatView chats={chats} active onOpenDrawer={nothing} drawerOpen={false} showMenuButton={false}
          onUsePrompt={nothing} onNewChat={nothing} composerFocus={0} incoming={null} openedFiles={openedFiles} />
      </ToastProvider>
    )
  }
  const uploads: string[] = []
  on('POST', /^\/api\/documents/, (call) => { uploads.push(call.path); return json({ detail: 'x' }, 500) })
  const { status, ...starting } = studio.value
  studio.value = starting
  act(() => root.render(<Started />))
  await settle()
  act(() => {
    window.studioOpenFiles!([{ name: 'One.txt', data: btoa('1') }])
    window.studioOpenFiles!([{ name: 'Two.txt', data: btoa('2') }])
  })
  await settle()
  expect(host.textContent).not.toContain('One.txt')
  studio.value = { ...starting, status }
  act(() => root.render(<Started />))
  await settle()
  for (const name of ['One.txt', 'Two.txt']) expect([name, host.textContent!.split(name).length - 1 > 0]).toEqual([name, true])
  const before = calls.filter((c) => c.method === 'POST').length
  act(() => window.studioOpenFiles!([{ name: 'Three.txt', data: btoa('3') }]))
  await settle()
  expect(host.textContent).toContain('Three.txt')
  expect(calls.filter((c) => c.method === 'POST').length).toBe(before + 1)
})

describe('a long chat', () => {
  const LONG = Array.from({ length: 100 }, (_, i) => (i % 2 ? A(`a${i}`, `Answer ${i}`) : Q(`q${i}`, `Question ${i}`)))
  const shown = () => [...host.querySelectorAll('.msg__bubble, .msg--ai .md')].map((e) => e.textContent)

  it('is not drawn again while a message is written', async () => {
    chat = CHAT(LONG)
    await open()
    expect(new Set(drawn).size).toBe(50)
    drawn.length = 0
    for (const words of ['T', 'Th', 'The next question']) type(field(), words)
    await settle()
    expect(drawn).toEqual([])
    // what the messages can do still knows what is there now
    act(() => host.querySelector<HTMLElement>('[data-msg-id="q98"] [data-act="edit"]')!.click())
    expect(host.querySelector<HTMLTextAreaElement>('[data-msg-id="q98"] textarea')!.value).toBe('Question 98')
    expect(field().value).toBe('The next question')
  })

  it('draws only the answer that comes in', async () => {
    chat = CHAT(LONG)
    let more: (event: string, data: unknown) => void = () => {}
    let n = 0
    on('POST', /messages$/, () => new Response(new ReadableStream({ start: (c) => {
      more = (event, data) => c.enqueue(new TextEncoder().encode(`id: r1-${++n}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`))
    } }), { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    await send('Go on')
    more('token', { text: 'One' })
    await settle()
    drawn.length = 0
    for (const text of [' two', ' three', ' four']) {
      more('token', { text })
      await settle()
    }
    expect(shown().at(-1)).toBe('One two three four')
    expect(drawn).toEqual([])
  })

  it('opens with its end, the rest follows', async () => {
    chat = CHAT(LONG)
    await open()
    expect(drawn.slice(0, 15)).toEqual(LONG.slice(70).filter((m) => m.role === 'assistant').map((m) => m.id))
    expect(shown()).toEqual(LONG.map((m) => m.content))
  })
})

describe('a refused message', () => {
  it('keeps the text and says why', async () => {
    on('POST', /messages$/, () => json({ detail: 'Your message is too long for this chat.' }, 409))
    await open()
    await send('A long question')
    expect(field().value).toBe('A long question')
    expect(alerts()).toContain('Your message is too long for this chat.')
    expect(host.querySelectorAll('.msg--user')).toHaveLength(2)
  })

  it('keeps the text when Studio cannot be reached', async () => {
    on('POST', /messages$/, () => Promise.reject(new TypeError('network')))
    await open()
    await send('Still here')
    expect(field().value).toBe('Still here')
    expect(alerts()).toContain('Studio is not running')
  })

  it('comes back with its text when it is stopped while Studio still looks for what goes along', async () => {
    let refuse = (_: Response) => {}
    on('POST', /messages$/, () => new Promise((resolve) => { refuse = resolve }))
    on('POST', /stop$/, () => { refuse(json({ detail: 'Stopped before.', code: 'stopped' }, 409)); return json({ stopped: true }) })
    await open()
    await send('Not this')
    expect([field().value, host.querySelectorAll('.msg--user').length]).toEqual(['', 3])
    await click('Stop answer')
    expect([field().value, host.querySelectorAll('.msg--user').length, alerts()]).toEqual(['Not this', 2, ''])
    expect(button('Stop answer')).toBeUndefined()
  })

  it('waits quietly only when an answer is already running', async () => {
    on('POST', /messages$/, () => json({ detail: 'An answer is already running in this chat.', code: 'busy' }, 409))
    await open()
    await send('Next')
    expect(field().value).toBe('Next')
    expect(alerts()).toBe('')
  })

  it('names the limit before sending', async () => {
    await open()
    await send('x'.repeat(100_001))
    expect(sent(/messages$/)).toHaveLength(0)
    expect(alerts()).toContain('100,001 characters. At most 100,000')
    expect(field().value).toHaveLength(100_001)
  })
})

describe('edit and regenerate', () => {
  it('a refused edit shows the chat as the server has it and keeps the new text', async () => {
    on('POST', /edit$/, () => json({ detail: 'Not now.' }, 503))
    await open()
    act(() => host.querySelector<HTMLButtonElement>('[data-act=edit]')!.click())
    type(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!, 'First, changed')
    act(() => host.querySelector('.msg-edit')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!.value).toBe('First, changed')
    expect(host.textContent).toContain('Two')
    expect(alerts()).toContain('Not now.')
  })

  it('a failed new answer brings the old one back and is not announced as ready', async () => {
    on('POST', /regenerate$/, () => sse(['loading', {}], ['error', { detail: 'Text model not found.' }]))
    await open()
    await click('Answer again')
    expect([...host.querySelectorAll('.msg--ai')].at(-1)?.textContent).toContain('Two')
    expect(alerts()).toContain('Text model not found.')
    expect(host.querySelector('p.sr-only[role=status]')?.textContent).not.toContain('Answer ready')
  })

  it('answers again also when the id of a question does not fit into a selector', async () => {
    vi.stubGlobal('CSS', { escape: (s: string) => s.replace(/\W/g, '\\$&') })
    chat = CHAT([Q('q1"]', 'First'), A('a1', 'One')])
    on('POST', /regenerate$/, () => sse(['done', { message: A('a9', 'Another one') }]))
    await open()
    await click('Answer again')
    expect(sent(/regenerate$/)).toHaveLength(1)
    expect(host.querySelector('.msg--user')?.textContent).toContain('First')
  })

  it('leads to the previous answers in the place of the answer, where they can be used again', async () => {
    chat = CHAT([Q('q1', 'First', { answer_versions: ['**Old** answer', 'Older'] }), A('a1', 'New answer')])
    on('POST', /versions\/0\/use$/, () => json(CHAT([Q('q1', 'First', { answer_versions: ['Older', 'New answer'] }), A('a9', '**Old** answer')])))
    await open()
    expect(host.querySelector('.msg--ai')?.textContent).toContain('New answer')
    expect(host.querySelector('.msg--ai .pager')?.textContent).toBe('3 of 3')
    const again = () => host.querySelector('.msg--ai [aria-label="Answer again"]')
    expect(again()).not.toBeNull()
    await click('Next version') // there is none: nothing happens
    await click('Previous version')
    await click('Previous version')
    expect(document.activeElement).toBe(button('Previous version'))
    expect(host.querySelector('.msg--ai .pager')?.textContent).toBe('1 of 3')
    expect(host.querySelectorAll('.msg--ai')).toHaveLength(1)
    expect(host.querySelector('.msg--ai strong')?.textContent).toBe('Old')
    expect(again()).toBeNull() // it would not be this one that gets a new version
    await click('Use this answer')
    expect(sent(/messages\/q1\/versions\/0\/use$/)).toHaveLength(1)
    expect(host.querySelector('.msg--ai strong')?.textContent).toBe('Old')
    expect(host.querySelector('.msg--ai .pager')?.textContent).toBe('3 of 3')
    expect(document.body.textContent).toContain('The arrows below it lead to the other one')
  })

  it('keeps what followed a question that was changed, one step back', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'One'), Q('q2', 'Second'), A('a2', 'Two')])
    on('POST', /edit$/, () => {
      chat = CHAT([Q('q1', 'First, but else', { course: { at: 1, count: 2 } }), A('a9', 'New')])
      return sse(['token', { text: 'New' }], ['done', { message: A('a9', 'New') }])
    })
    on('POST', /course\/0$/, () => json(CHAT([Q('q1', 'First', { course: { at: 0, count: 2 } }), A('a1', 'One'), Q('q2', 'Second'), A('a2', 'Two')])))
    await open()
    act(() => host.querySelector<HTMLButtonElement>('[data-act=edit]')!.click())
    expect(host.querySelector('.msg-edit')?.textContent).toContain('is kept')
    type(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!, 'First, but else')
    act(() => host.querySelector('.msg-edit')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect(host.querySelector('.msg--user .pager')?.textContent).toBe('2 of 2')
    await click('Previous version')
    expect(sent(/messages\/q1\/course\/0$/)).toHaveLength(1)
    expect([...host.querySelectorAll('.msg__bubble')].map((b) => b.textContent)).toEqual(['First', 'Second'])
    expect(host.querySelector('.msg--user .pager')?.textContent).toBe('1 of 2')
  })

  it.each([['First', 1], ['Another question', 0]])('sent again as “%s”: earlier answers only stay with their question', async (question, kept) => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'One')])
    on('POST', /edit$/, () => new Response(new ReadableStream({ start() {} }), { headers: { 'content-type': 'text/event-stream' } })) // still writing
    await open()
    act(() => host.querySelector<HTMLButtonElement>('[data-act=edit]')!.click())
    type(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!, question)
    act(() => host.querySelector('.msg-edit')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect(sent(/edit$/)).toHaveLength(1)
    expect(current.active!.messages[0].answer_versions ?? []).toHaveLength(kept)
  })

  it('an answer with a picture is no previous text: it stays whole, one step back at the question', async () => {
    const picture = A('a1', 'Here it is', { auftraege: [{ id: 7, modus: 'bild' }] })
    chat = CHAT([Q('q1', 'First'), picture])
    let finish!: () => void
    on('POST', /regenerate$/, () => new Response(new ReadableStream({
      start: (c) => { finish = () => { c.enqueue(new TextEncoder().encode(`event: done\ndata: ${JSON.stringify({ message: A('a9', 'Only text') })}\n\n`)); c.close() } },
    }), { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    await click('Answer again')
    expect(host.querySelector('.msg--ai .pager')).toBeNull()
    chat = CHAT([Q('q1', 'First', { course: { at: 1, count: 2 } }), A('a9', 'Only text')])
    await act(async () => finish())
    await settle()
    expect(host.querySelector('.msg--user .pager')?.textContent).toBe('2 of 2')
    expect(host.querySelector('.msg--ai .pager')).toBeNull()
  })

  it('claims no other answer when there was none', async () => {
    chat = CHAT([Q('q1', 'First', { answer_versions: ['Old'] }), A('a1', '', { stopped: true })])
    on('POST', /versions\/0\/use$/, () => json(CHAT([Q('q1', 'First', { answer_versions: [] }), A('a9', 'Old')])))
    await open()
    await click('Previous version')
    await click('Use this answer')
    expect(document.body.textContent).toContain('This answer is back in the chat.')
    expect(document.body.textContent).not.toContain('The arrows below it')
  })
})

describe('an answer without a text', () => {
  const thought = { thinking: 'Hm, `', stats: { finish_reason: 'stop', tokens: 8 } }

  it('says so and offers a new one', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', '', thought)])
    on('POST', /regenerate$/, () => sse(['token', { text: 'Now' }], ['done', { message: A('a9', 'Now') }]))
    await open()
    expect(host.querySelector('.msg-cut')?.textContent).toContain('No answer received')
    await click('Answer again')
    expect(sent(/regenerate$/)).toHaveLength(1)
    expect(host.querySelector('.msg-cut')).toBeNull()
  })

  it('says nothing where there is something else to see', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', '', { ...thought, stopped: true }), Q('q2', 'Second'), A('a2', 'Two', thought)])
    await open()
    expect(host.querySelector('.msg-cut')).toBeNull()
  })
})

describe('an edit that broke off', () => {
  const kept = { message_id: 'q1', content: 'First, but longer', answer: 'Half an **ans' }
  const card = () => host.querySelector('[data-interrupted-edit]')

  it('shows question and answer, and can be taken over', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'One')], { interrupted_edit: kept })
    on('POST', /messages\/q1\/edit$/, () => {
      chat = CHAT([Q('q1', 'First, but longer'), A('a9', 'New')])
      return sse(['token', { text: 'New' }], ['done', { message: { id: 'a9' }, stats: {} }])
    })
    await open()
    expect(card()?.textContent).toContain('First, but longer')
    expect(card()?.textContent).toContain('Half an')
    await click('Use this question')
    expect(card()).toBeNull()
    expect(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!.value).toBe('First, but longer')
    act(() => host.querySelector('.msg-edit')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect(sent(/edit$/)[0].body).toMatchObject({ content: 'First, but longer' })
    expect(card()).toBeNull()
  })

  it('can be discarded', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'One')], { interrupted_edit: kept })
    on('PATCH', /c1$/, () => json(CHAT([Q('q1', 'First'), A('a1', 'One')])))
    await open()
    await click('Discard')
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ interrupted_edit: null })
    expect(card()).toBeNull()
    expect(host.textContent).toContain('One')
  })
})

describe('messages the server put back late', () => {
  it('appear once the next answer is there', async () => {
    const all = chat.messages
    chat = CHAT([Q('q1', 'First, changed')])
    on('POST', /messages$/, () => {
      chat = CHAT([...all, Q('q3', 'Next'), A('a3', 'Ok')])
      return sse(['token', { text: 'Ok' }], ['done', { message: { id: 'a3' }, stats: {} }])
    })
    await open()
    await send('Next')
    expect([...host.querySelectorAll('[data-msg-id]')].map((e) => e.getAttribute('data-msg-id'))).toEqual(['q1', 'a1', 'q2', 'a2', 'q3', 'a3'])
  })
})

describe('an answer another window started', () => {
  it.each(['button', 'Escape'])('can be stopped with %s', async (how) => {
    chat = CHAT([Q('q1', 'First')], { generating: true })
    on('GET', /stream/, () => new Response(new ReadableStream(), { headers: { 'content-type': 'text/event-stream' } }))
    on('POST', /stop$/, () => {
      chat = CHAT([Q('q1', 'First'), A('a1', 'Half', { stopped: true })])
      return json({ stopped: true })
    })
    await open()
    if (how === 'button') await click('Stop answer')
    else {
      act(() => field().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })))
      await settle()
    }
    expect(sent(/c1\/stop$/)).toHaveLength(1)
    expect(host.textContent).toContain('Half')
    expect(button('Send')).toBeTruthy()
  })
})

describe('a chat another window writes in', () => {
  const ids = () => [...host.querySelectorAll('[data-msg-id]')].map((e) => e.getAttribute('data-msg-id'))
  const news = async (detail: Record<string, unknown>) => {
    act(() => void window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail })))
    await settle()
  }
  const editFirst = async (text: string) => {
    act(() => host.querySelector<HTMLButtonElement>('[data-act=edit]')!.click())
    type(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!, text)
    act(() => host.querySelector('.msg-edit')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
  }
  const stale = () => json({ detail: 'This chat has newer messages.', code: 'stale' }, 409)

  it('an edit that would replace unseen messages is refused: they appear and the text stays', async () => {
    await open()
    on('POST', /edit$/, () => stale())
    chat = CHAT([...chat.messages, Q('q3', 'Third'), A('a3', 'Three')])
    await editFirst('First, changed')
    expect(sent(/edit$/)[0].body).toMatchObject({ last_message_id: 'a2' })
    expect(ids()).toEqual(['q1', 'a1', 'q2', 'a2', 'q3', 'a3'])
    expect(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!.value).toBe('First, changed')
    expect(alerts()).toContain('This chat has newer messages.')
    // now the page knows them
    act(() => host.querySelector('.msg-edit')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect(sent(/edit$/)[1].body).toMatchObject({ last_message_id: 'a3' })
  })

  it('"Answer again" says which answer it means', async () => {
    await open()
    on('POST', /regenerate$/, () => stale())
    chat = CHAT([...chat.messages, Q('q3', 'Third'), A('a3', 'Three')])
    await click('Answer again')
    expect(sent(/regenerate$/)[0].body).toEqual({ last_message_id: 'a2' })
    expect(ids()).toHaveLength(6)
    expect(alerts()).toContain('This chat has newer messages.')
  })

  it('the text of an edit is kept when its question is gone', async () => {
    await open()
    on('POST', /edit$/, () => stale())
    chat = CHAT([Q('q9', 'Other'), A('a9', 'Nine')])
    type(field(), 'a draft')
    await editFirst('First, changed')
    expect(host.querySelector('#msg-edit-input')).toBeNull()
    expect(field().value).toBe('a draft\nFirst, changed')
    expect(alerts()).toContain('Your text is in the message field now')
  })

  it('shows an answer that starts and ends elsewhere, and keeps draft and edit box', async () => {
    await open()
    type(field(), 'half a thought')
    act(() => host.querySelector<HTMLButtonElement>('[data-act=edit]')!.click())
    type(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!, 'half an edit')
    const box = host.querySelector('#msg-edit-input')
    let live!: ReadableStreamDefaultController<Uint8Array>
    on('GET', /stream/, () => new Response(new ReadableStream({ start: (c) => { live = c } }), { headers: { 'content-type': 'text/event-stream' } }))
    const before = chat.messages
    chat = CHAT([...before, Q('q3', 'Third')], { generating: true })
    await news({ id: 'c1', generating: true, run: 'r7', last_message_id: 'q3' })
    expect(ids()).toContain('q3')
    expect(button('Stop answer')).toBeTruthy()

    chat = CHAT([...before, Q('q3', 'Third'), A('a3', 'Three')])
    act(() => {
      live.enqueue(new TextEncoder().encode(`id: r7-1\nevent: done\ndata: ${JSON.stringify({ message: { id: 'a3' }, stats: {} })}\n\n`))
      live.close()
    })
    await settle()
    expect(ids().at(-1)).toBe('a3')
    expect(button('Stop answer')).toBeUndefined()
    expect(field().value).toBe('half a thought')
    expect(host.querySelector('#msg-edit-input')).toBe(box)
    expect((box as HTMLTextAreaElement).value).toBe('half an edit')
  })

  it('keeps an open edit while another chat is looked at', async () => {
    on('GET', /^\/api\/chats\/c2$/, () => json({ ...CHAT([Q('p1', 'Elsewhere'), A('p2', 'Yes')]), id: 'c2' }))
    await open()
    act(() => host.querySelector<HTMLButtonElement>('[data-act=edit]')!.click())
    type(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!, 'half an edit')
    act(() => current.selectChat('c2'))
    await settle()
    expect(ids()).toEqual(['p1', 'p2'])
    expect(host.querySelector('#msg-edit-input')).toBeNull()
    act(() => current.selectChat('c1'))
    await settle()
    expect(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!.value).toBe('half an edit')
  })

  it('says that the chat was deleted elsewhere, and keeps it readable with the text', async () => {
    await open()
    type(field(), 'a draft')
    await news({ id: 'c1', deleted: true })
    expect(alerts()).toContain('This chat was deleted in another window.')
    expect(ids()).toHaveLength(4)
    expect(field().value).toBe('a draft')
    expect(current.chats).toEqual([])
  })

  it('says nothing about a chat deleted in this window', async () => {
    on('DELETE', /chats\/c1$/, () => new Response(null, { status: 204 }))
    await open()
    await act(async () => { const gone = current.remove('c1'); window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail: { id: 'c1', deleted: true } })); await gone })
    await settle()
    expect(alerts()).toBe('')
  })

  it('leaves the live text to one window: the browser has only six connections for all of them', async () => {
    const taken = vi.fn(async (_name: string, _options: unknown, go: (lock: null) => unknown) => go(null))
    Object.defineProperty(navigator, 'locks', { configurable: true, value: { request: taken } })
    try {
      await open()
      const before = chat.messages
      chat = CHAT([...before, Q('q3', 'Third')], { generating: true })
      await news({ id: 'c1', generating: true, run: 'r7', last_message_id: 'q3' })
      expect(taken).toHaveBeenCalled()
      expect(calls.some((c) => c.path.includes('/stream'))).toBe(false)
      expect(ids()).toContain('q3')
      expect(button('Stop answer')).toBeTruthy()
      // the end arrives over the status stream, not only with the next look
      chat = CHAT([...before, Q('q3', 'Third'), A('a3', 'Three')])
      await news({ id: 'c1', generating: false, run: 'r7', last_message_id: 'a3' })
      expect(ids().at(-1)).toBe('a3')
      expect(button('Stop answer')).toBeUndefined()
    } finally {
      Reflect.deleteProperty(navigator, 'locks')
    }
  })

  it('notices after a pause that another window continued the last answer', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'One, cut')])
    await open()
    chat = CHAT([Q('q1', 'First'), A('a1', 'One, cut and then finished')])
    await news({ missed: true })
    expect(host.textContent).toContain('and then finished')
  })

  it('catches up after a pause, and leaves a chat without news alone', async () => {
    on('POST', /messages$/, () => {
      chat = CHAT([...chat.messages, Q('q3', 'Third')])
      return sse(['error', { detail: 'The model failed.' }])
    })
    await open()
    await send('Third')
    expect(host.textContent).toContain('The model failed.')
    await news({ missed: true })
    expect(host.textContent).toContain('The model failed.') // it exists only in this window
    chat = CHAT([...chat.messages, A('a3', 'Three')])
    await news({ missed: true })
    expect(ids().at(-1)).toBe('a3')
  })

  it('knows its own questions after two failures in a row, so an edit is not refused as stale', async () => {
    let n = 2
    on('POST', /messages$/, (call) => {
      chat = CHAT([...chat.messages, Q(`q${++n}`, String(call.body!.content))])
      return sse(['error', { detail: 'The model failed.' }])
    })
    await open()
    await send('Third')
    await send('Fourth')
    expect(ids().filter(Boolean)).toEqual(['q1', 'a1', 'q2', 'a2', 'q3', 'q4'])
    expect(host.querySelectorAll('[data-act=edit]')).toHaveLength(4)
    await editFirst('First, changed')
    expect(sent(/edit$/)[0].body).toMatchObject({ last_message_id: 'q4' })
  })

  it('does not load the chat again for an answer this window streamed itself', async () => {
    on('POST', /messages$/, () => sse(['done', { message: A('a3', 'Three') }]))
    await open()
    await send('Third')
    const loads = calls.length
    await news({ id: 'c1', generating: false, run: 'r1', last_message_id: 'a3' })
    expect(calls).toHaveLength(loads)
  })
})

describe('waiting for the first word', () => {
  /** An answer whose events come one by one. */
  const answer = async () => {
    let push!: (event: string, data?: unknown) => void
    let n = 0
    const body = new ReadableStream<Uint8Array>({ start(ctrl) {
      push = (event, data = {}) => ctrl.enqueue(new TextEncoder().encode(`id: r1-${++n}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`))
    } })
    on('POST', /messages$/, () => new Response(body, { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    await send('Third')
    return async (event: string, data?: unknown) => { push(event, data); await settle() }
  }
  const status = () => host.querySelector('.msg-status')?.textContent
  const later = async (seconds: number) => {
    vi.setSystemTime(Date.now() + seconds * 1000)
    await act(() => new Promise((r) => setTimeout(r, 1050)))
  }
  beforeEach(() => void vi.useFakeTimers({ toFake: ['Date'] }))
  afterEach(() => void vi.useRealTimers())

  it('says what happens: loading only while it loads, then reading, with its progress for a long text', async () => {
    const tell = await answer()
    await tell('loading', { model: 'Gemma' })
    expect(status()).toContain('is loading')
    await tell('reading')
    expect(status()).toBe('') // a short question is read in a moment: three dots
    await later(12)
    expect(status()).toMatch(/^Reading your message · 1[23] s$/)
    await tell('reading', { done: 3000, total: 7500 })
    expect(status()).toMatch(/^Reading your message · 40% · 1\d s$/)
    await later(200)
    expect(status()).toContain('quit Studio and open it again')
    await tell('reading', { done: 6000, total: 7500 })
    expect(status()).toMatch(/80% · 4 min$/)
    await tell('token', { text: 'So' })
    expect(status()).toBeUndefined()
  })

  it('forgets what it waited for as soon as the question is read', async () => {
    const tell = await answer()
    await tell('waiting', { reason: 'Studio is still answering in “Other”.' })
    expect(status()).toContain('Other')
    await tell('reading')
    expect(status()).toBe('')
  })

  it('shows that it goes on after the model used a tool', async () => {
    const tell = await answer()
    await tell('reading')
    await tell('token', { text: 'I will look.' })
    await tell('reading')
    await later(5)
    expect(status()).toMatch(/^Going on · [56] s$/)
    expect(host.querySelector('.msg--ai.is-streaming .md')?.textContent).toContain('I will look.')
  })

  it('says beside the circle that it stops', async () => {
    on('POST', /stop$/, () => json({ stopped: true }))
    const tell = await answer()
    await tell('reading')
    await click('Stop answer')
    expect(status()).toContain('Stopping')
  })
})

describe('an answer that did not come', () => {
  const failed = (answer: unknown[]) => () => {
    chat = CHAT([Q('q1', 'First', answer.length ? {} : { answer_error: 'The chat model stopped.' }), ...answer])
    return sse(...(answer.length ? [['token', { text: 'Half' }] as [string, unknown]] : []), ['error', { detail: 'The chat model stopped.' }])
  }
  const last = () => [...host.querySelectorAll('.msg--ai')].at(-1)!
  /** What stands there and what can be done about it. */
  const seen = () => [last().querySelector('.error-note, .msg-cut')?.className, last().textContent]
  const reload = async () => {
    act(() => root.unmount())
    root = createRoot(host)
    await open()
  }
  beforeEach(() => { chat = CHAT([]) })

  it('can be asked for again with one click, with other models beside it, and looks the same after a reload', async () => {
    const model = (id: string, name: string) => ({ id, name, roles: ['chat'], state: 'installed', active: id === 'a', verified: true, supported: true, requires: [] })
    on('GET', /^\/api\/models/, () => json({ models: [model('a', 'Qwen'), model('b', 'Gemma')], active: { chat: 'a' } }))
    on('POST', /messages$/, failed([]))
    await open()
    await send('First')
    const before = seen()
    expect(last().textContent).toMatch(/The chat model stopped\..*Try again.*Try another model/)
    await reload()
    expect(seen()).toEqual(before)
    on('POST', /regenerate$/, () => {
      chat = CHAT([Q('q1', 'First'), A('a1', 'Here')])
      return sse(['token', { text: 'Here' }], ['done', { message: A('a1', 'Here') }])
    })
    await click('Try again')
    expect(sent(/regenerate$/)).toHaveLength(1)
    expect(host.querySelectorAll('.msg--user')).toHaveLength(1)
    expect(last().textContent).toContain('Here')
    expect(alerts()).toBe('')
  })

  it('keeps what was written of it, before and after a reload', async () => {
    on('POST', /messages$/, failed([A('a1', 'Half', { interrupted: true, error: 'The chat model stopped.' })]))
    await open()
    await send('First')
    const before = seen()
    expect(last().textContent).toMatch(/Half.*Interrupted.*The chat model stopped\..*Continue.*Answer again/)
    await reload()
    expect(seen()).toEqual(before)
  })

  it('has no button to try again without a chat model, but the way to one', async () => {
    studio.value.status = { llm: { state: 'idle' }, features: { chat: { reason: 'model_missing' } } } as unknown as Status
    chat = CHAT([Q('q1', 'First', { answer_error: 'No chat model.' })])
    await open()
    expect(button('Try again')).toBeUndefined()
    expect(host.querySelector('.error-note .btn')).toBeTruthy()
  })

  it('a new answer that failed can be asked for again from the message', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'One')])
    on('POST', /regenerate$/, () => sse(['error', { detail: 'The chat model stopped.' }]))
    await open()
    await click('Answer again')
    expect(alerts()).toContain('The chat model stopped.')
    await click('Try again')
    expect(sent(/regenerate$/)).toHaveLength(2)
  })
})

describe('an answer that was stopped', () => {
  it('goes on from where it stopped', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'One, two', { stopped: true })])
    on('POST', /continue$/, () => {
      chat = CHAT([Q('q1', 'First'), A('a1', 'One, two, three')])
      return sse(['token', { text: ', three' }], ['done', { message: A('a1', 'One, two, three') }])
    })
    await open()
    expect(host.querySelector('.msg__foot')?.textContent).toContain('stopped')
    await click('Continue')
    expect(sent(/continue$/)).toHaveLength(1)
    expect(host.querySelector('.msg--ai .md')?.textContent).toBe('One, two, three')
    expect(host.querySelector('.msg__foot')?.textContent).not.toContain('stopped')
    expect(button('Continue')).toBeUndefined()
  })

  it('does not go on where a program was asked: its result would be missing', async () => {
    const call = { id: 'k', tool: 'x', name: 'x', server: 's', server_name: 'S', arguments: {}, state: 'done' }
    chat = CHAT([Q('q1', 'First'), A('a1', 'One, two', { stopped: true, calls: [call] })])
    await open()
    expect(button('Continue')).toBeUndefined()
  })
})

describe('when Studio is gone while it answers', () => {
  let live: ReadableStreamDefaultController
  const gone = async (more = {}, text = 'Half of it') => {
    chat = CHAT([Q('q1', 'First')], { generating: true, ...more })
    on('GET', /stream/, () => new Response(new ReadableStream({ start: (c) => (live = c).enqueue(new TextEncoder().encode(`id: r1-1\nevent: token\ndata: ${JSON.stringify({ text })}\n\n`)) }), { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    expect(button('Stop answer')).toBeTruthy()
    studio.value = { ...studio.value, connection: 'offline' }
    act(() => root.render(<View />))
    await settle()
  }

  it('says so instead of “still being written”, and offers nothing that cannot work', async () => {
    await gone()
    expect(alerts()).toMatch(/not answering any more.*saved/)
    expect(host.querySelector('.msg--ai')?.textContent).toContain('Half of it')
    expect(host.querySelector('.msg-status')).toBeNull()
    expect(host.querySelector('.composer-above')?.textContent).toBe('')
    expect(button('Stop answer')).toBeUndefined()
  })

  it('does not call a temporary chat saved, and lets its text be copied with its sources', async () => {
    const lease = { n: 1, name: 'lease.txt', rel: 'Contracts/lease.txt', pfad: '/x', folder: 'f1', path: 'lease.txt', text: '900 euros', score: 1 }
    await gone({ temporary: true, messages: [Q('q1', 'First', { wissen: [lease] })] }, '900 euros [W1]. And')
    expect(alerts()).toContain('A temporary chat is not saved.')
    const write = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: write } })
    await click('Copy text')
    delete (navigator as { clipboard?: unknown }).clipboard
    expect(write).toHaveBeenLastCalledWith('900 euros [1]. And\n\nSources\n[1] Contracts/lease.txt')
  })

  it('ends the answer of a temporary chat that is gone once Studio is back, and its text can still be copied', async () => {
    await gone({ temporary: true })
    live.error(new TypeError('connection lost'))
    await settle()
    on('GET', /^\/api\/chats\/c1/, () => json({ detail: 'This chat does not exist.' }, 404))
    studio.value = { ...studio.value, connection: 'live' }
    act(() => root.render(<View />))
    act(() => void window.dispatchEvent(new Event('online')))
    await settle()
    expect(alerts()).toContain('This temporary chat is gone')
    const answer = host.querySelector('.msg--ai')!
    expect(answer.querySelector('.msg-status')).toBeNull()
    expect(answer.textContent).toContain('Half of it')
    expect(answer.querySelector('.msg-cut')?.textContent).toBe('InterruptedThe answer did not finish.')
    expect(button('Copy answer')).toBeTruthy()
  })
})

describe('an answer in another chat', () => {
  it('is named, with a way there', async () => {
    on('GET', /^\/api\/chats$/, () => json([{ id: 'c1', title: 'Contracts', updated_at: '2026-12-20T08:00:00Z' }, { id: 'c2', title: 'Garden', updated_at: '2026-12-19T08:00:00Z' }]))
    on('GET', /^\/api\/chats\/c2$/, () => json({ ...CHAT([Q('g1', 'Roses?'), A('g2', 'Yes')]), id: 'c2' }))
    on('POST', /messages$/, () => new Response(new ReadableStream(), { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    await send('Third')
    act(() => current.selectChat('c2'))
    await settle()
    expect(host.querySelector('.composer-info')?.textContent).toContain('Studio is still answering in “Contracts”.')
    await click('Go to that chat')
    expect(current.activeId).toBe('c1')
    expect(host.querySelector('.composer-info')).toBeNull()
  })
})

describe('an answer that a full disk did not take', () => {
  it('stays with its text to copy, says why, and that it is saved later', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'A long answer')], { unsaved: true })
    await open()
    const strip = () => host.querySelector('.msg-cut')?.textContent
    expect(strip()).toMatch(/Not saved yet.*disk is full/)
    expect(button('Copy text')).toBeTruthy()
    act(() => void window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail: { id: 'c1', generating: false, unsaved: false, last_message_id: 'a1' } })))
    await settle()
    expect(strip()).toBeUndefined()
    expect(document.body.textContent).toContain('The answer is saved now.')
  })
})

describe('while an answer streams', () => {
  it('finished parts and earlier answers are not built again', async () => {
    let push!: (n: number, text: string) => void
    const body = new ReadableStream<Uint8Array>({ start(ctrl) {
      push = (n, text) => ctrl.enqueue(new TextEncoder().encode(`id: r1-${n}\nevent: token\ndata: ${JSON.stringify({ text })}\n\n`))
    } })
    chat = CHAT([Q('q1', 'First'), A('a1', '```text\nold\n```')])
    on('POST', /messages$/, () => new Response(body, { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    await send('Go')
    push(1, '```text\nnew\n```\n\nand')
    await settle()
    const before = [...host.querySelectorAll('.md-code')]
    expect(before).toHaveLength(2)
    push(2, ' more')
    await settle()
    expect(host.textContent).toContain('and more')
    expect([...host.querySelectorAll('.md-code')].every((el, i) => el === before[i])).toBe(true)
  })
})

describe('loading the model ahead', () => {
  const asked = () => sent(/llm\/preload$/).map((c) => c.body)
  const pause = () => act(() => new Promise((r) => setTimeout(r, 350)))

  it('starts with typing, not with opening a chat or the field', async () => {
    localStorage.setItem('studio.text.chat.c1', 'half a question')
    await open()
    act(() => field().focus())
    await pause()
    expect(asked()).toEqual([])
    type(field(), 'half a question, and')
    await pause()
    expect(asked()).toEqual([{ chat_id: 'c1', images: false }])
    expect(alerts()).toBe('') // the fake server does not know the request, like an older one
  })

  it('is left out for a message that is already sent', async () => {
    on('POST', /messages$/, () => sse(['done', { message: A('a3', 'Ok') }]))
    await open()
    await send('Quick')
    await pause()
    expect(asked()).toEqual([])
  })
})

describe('attachments and errors of a message', () => {
  let kind: string
  const attach = async (...names: string[]) => {
    const input = host.querySelector<HTMLInputElement>('.composer input[type=file]')!
    Object.defineProperty(input, 'files', { configurable: true, value: names.map((n) => new File(['x'], n, { type: kind })) })
    act(() => void input.dispatchEvent(new Event('change', { bubbles: true })))
    await settle()
  }
  const attached = () => [...host.querySelectorAll('.doc-chip__name')].map((e) => e.textContent)
  beforeEach(() => {
    let n = 0
    kind = 'text/plain'
    on('POST', /^\/api\/dokumente/, (call) => json({ id: `d${++n}`, name: new URLSearchParams(call.path.split('?')[1]).get('name'), kind: 'txt', tokens: 5 }, 201))
    on('GET', /^\/api\/chats$/, () => json([{ id: 'c1', title: 'Contracts', updated_at: '2026-12-20T08:00:00Z' }, { id: 'c2', title: 'Beta', updated_at: '2026-12-19T08:00:00Z' }]))
    on('GET', /^\/api\/chats\/c2$/, () => json({ ...CHAT([Q('b1', 'Beta'), A('b2', 'Two')]), id: 'c2' }))
  })

  it('stay with their chat and are there again', async () => {
    on('POST', /c1\/messages$/, () => json({ detail: 'Together the documents are too long.' }, 422))
    on('POST', /c2\/messages$/, () => sse(['done', { message: A('b4', 'Ok') }]))
    await open()
    await attach('a.txt', 'b.txt')
    await send('Compare them')
    expect([alerts(), attached()]).toEqual([expect.stringContaining('too long'), ['a.txt', 'b.txt']])
    act(() => api().selectChat('c2'))
    await settle()
    expect([alerts(), attached()]).toEqual(['', []])
    await send('Hello')
    expect(sent(/c2\/messages$/)[0].body).not.toHaveProperty('documents')
    act(() => api().selectChat('c1'))
    await settle()
    expect([field().value, attached()]).toEqual(['Compare them', ['a.txt', 'b.txt']])
    expect(alerts()).toContain('too long')
  })

  it('are still there after a reload, until they are sent or removed', async () => {
    on('POST', /c1\/messages$/, () => sse(['done', { message: A('a3', 'Ok') }]))
    on('DELETE', /^\/api\/dokumente/, () => new Response(null, { status: 204 }))
    const reload = async () => {
      act(() => root.unmount())
      root = createRoot(host)
      await open()
    }
    await open()
    await attach('a.txt', 'b.txt')
    await reload()
    expect(attached()).toEqual(['a.txt', 'b.txt'])
    act(() => api().selectChat('c2'))
    await settle()
    expect(attached()).toEqual([])
    act(() => api().selectChat('c1'))
    await settle()
    await click('Remove a.txt')
    await reload()
    expect(attached()).toEqual(['b.txt'])
    await send('Read it')
    expect(sent(/c1\/messages$/)[0].body).toMatchObject({ documents: ['d2'] })
    await reload()
    expect(attached()).toEqual([])
    expect(Object.keys(localStorage).filter((k) => k.includes('files.'))).toEqual([])
  })

  it('that nobody can draw are left out', async () => {
    const bad = { toString: 1 }
    const put = (kind: string, list: unknown[]) => localStorage.setItem(`studio.text.files.${kind}.${chatDraft('c1')}`, JSON.stringify(list))
    put('documents', [{ id: 'd1', name: bad, kind: 'txt' }, null, { id: 'd2', name: 'b.txt' }, { id: 'd3', name: 'c.txt', kind: 'txt', tokens: bad }, { id: 'd4', name: 'good.txt', kind: 'txt', page_count: null, tokens: 5 }])
    put('images', [{ id: 'cb-1', name: [1] }, { id: 'cb-2', name: 'good.jpg', width: 4, height: 3 }])
    put('chats', [{ id: 'k1', title: bad }, { id: 'k2', title: 'Also bad', updated_at: bad }, { id: 'k3', title: 'Good chat', updated_at: '2026-12-20T08:00:00Z' }])
    await open()
    expect(attached().sort()).toEqual(['Good chat', 'good.txt'])
    expect(host.querySelectorAll('.composer img')).toHaveLength(1)
  })

  it('so is the reason why no answer came', async () => {
    chat = CHAT([Q('q1', 'First', { answer_error: 'Not enough memory.' })])
    await open()
    expect(host.textContent).toContain('Not enough memory.')
    expect(host.querySelectorAll('.msg--user')).toHaveLength(1)
    // only while the question is the last message
    chat = CHAT([Q('q1', 'First', { answer_error: 'Not enough memory.' }), A('a1', 'One')])
    act(() => root.unmount())
    root = createRoot(host)
    await open()
    expect(host.textContent).not.toContain('Not enough memory.')
  })

  it('so does the text of an edit that failed while another chat was open', async () => {
    let refuse!: (r: Response) => void
    on('POST', /edit$/, () => new Promise<Response>((r) => { refuse = r }))
    await open()
    act(() => host.querySelector<HTMLButtonElement>('[data-act=edit]')!.click())
    type(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!, 'First, changed')
    act(() => host.querySelector('.msg-edit')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    act(() => api().selectChat('c2'))
    await settle()
    refuse(json({ detail: 'Not now.' }, 503))
    await settle()
    expect([field().value, alerts()]).toEqual(['', ''])
    act(() => api().selectChat('c1'))
    await settle()
    expect(host.querySelector<HTMLTextAreaElement>('#msg-edit-input')!.value).toBe('First, changed')
    expect(alerts()).toContain('Not now.')
  })

  it('go on in the chat that was just made for them', async () => {
    on('POST', /^\/api\/chats$/, () => json({ id: 'c3', title: 'New', updated_at: '2026-12-20T09:00:00Z', messages: [] }, 201))
    on('POST', /c3\/messages$/, () => json({ detail: 'Too long.' }, 409))
    on('GET', /^\/api\/chats\/c3$/, () => json({ ...CHAT([]), id: 'c3' }))
    await open()
    on('GET', /^\/api\/chats$/, () => json([{ id: 'c3', title: 'New', updated_at: '2026-12-20T09:00:00Z' }]))
    act(() => api().newChat())
    await settle()
    await attach('a.txt')
    await send('First words')
    expect(api().activeId).toBe('c3')
    expect([field().value, attached()]).toEqual(['First words', ['a.txt']])
    expect(alerts()).toContain('Too long.')
    act(() => api().newChat())
    await settle()
    expect([alerts(), attached()]).toEqual(['', []])
  })

  it('what was sent takes no room, and a refused file does not stay behind', async () => {
    let done!: () => void
    on('POST', /c1\/messages$/, () => new Response(new ReadableStream({ start: (c) => { done = () => {
      c.enqueue(new TextEncoder().encode(`id: r1-1\nevent: done\ndata: ${JSON.stringify({ message: A('a3', 'Ok') })}\n\n`))
      c.close()
    } } }), { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    await attach('1.txt', '2.txt', '3.txt', '4.txt', '5.txt', '6.txt')
    expect(host.querySelectorAll('.doc-chip')).toHaveLength(6) // the sixth says that five are the most
    await send('Read them')
    expect(attached()).toEqual([])
    await attach('next.txt')
    expect(host.querySelector('.composer')!.textContent).not.toContain('At most')
    done()
    await settle()
    expect(attached()).toEqual(['next.txt'])
  })

  const why = () => alerts().trim()
  it('takes the files of LibreOffice and old Word, and hands over what the server says about the others', async () => {
    on('POST', /^\/api\/dokumente\?name=Kasse\.xls/, () => json({ detail: 'Save it as .xlsx, then it works.' }, 415))
    await open()
    await attach('Brief.odt', 'Liste.ods', 'Brief.doc', 'Kasse.xls')
    expect(attached()).toEqual(['Brief.odt', 'Liste.ods', 'Brief.doc', 'Kasse.xls'])
    expect(why()).toBe('Save it as .xlsx, then it works.')
  })

  it('tables and code are taken, other files are refused with the kinds that work', async () => {
    await open()
    const accept = host.querySelector<HTMLInputElement>('.composer input[type=file]')!.accept.split(',')
    expect(accept).toEqual(expect.arrayContaining(['.pdf', '.csv', '.html', '.ts', '.r']))
    await attach('list.CSV', 'main.rs')
    expect([attached(), why()]).toEqual([['list.CSV', 'main.rs'], ''])
    kind = '' // the browser knows no type for most of them
    await attach('a.sql', 'a.zip')
    expect(attached()).toEqual(['list.CSV', 'main.rs', 'a.sql', 'a.zip'])
    expect(why()).toContain('Studio reads PDF, Word, Excel, PowerPoint, LibreOffice, RTF, text, tables (CSV) and code.')
    expect(why()).toContain('save it as a PDF')
  })

  const SCAN = 'This PDF contains no readable text; it is probably a scan.'
  const refuseScan = (scan: unknown, detail = SCAN) => on('POST', /^\/api\/dokumente/, () => json({ detail, code: 'scan', scan }, 422))
  const READ = /^\/api\/workspace\/vision\/document\?name=scan\.pdf&id=[\w-]{36}$/
  const line = () => host.querySelector('.doc-chip__meta')?.textContent
  const page = (id: string | null, n: number) => act(() => void window.dispatchEvent(new CustomEvent(RECOGNITION_EVENT, { detail: { id, page: n, pages: 12 } })))
  const idOf = (n: number) => new URLSearchParams(sent(READ)[n].path.split('?')[1]).get('id')
  /** What a screen reader hears. */
  const heard = () => [...host.querySelectorAll('.doc-chip [role=status]')].map((e) => e.textContent)

  it('the text of a scan is read after a click, from the file that is already here', async () => {
    refuseScan({ pages: 12, model: null })
    let answer = (_: Response) => {}
    on('POST', READ, () => new Promise((done) => { answer = done }))
    on('POST', /messages$/, () => sse(['done', { message: A('a3', 'Ok') }]))
    await open()
    await attach('scan.pdf')
    expect([why(), heard()]).toEqual([SCAN, ['']])
    button('Read the text now')!.focus()
    await click('Read the text now')
    expect([line(), why()]).toEqual(['Reading the text of 12 pages …', ''])
    // it is one button that now stops, so the focus is still there
    expect(document.activeElement).toBe(button('Stop'))
    page('another', 7)
    expect(line()).toBe('Reading the text of 12 pages …')
    page(idOf(0), 3)
    // the page is only to be seen: a voice would never end
    expect([line(), heard()]).toEqual(['Reading page 3 of 12 …', ['scan.pdf: Reading the text of 12 pages …']])
    type(field(), 'What is this?')
    expect(button('Send')!.disabled).toBe(true)
    answer(json({ id: 'd9', name: 'scan.pdf', kind: 'pdf', pages_total: 12, page_count: 12, tokens: 900 }, 201))
    await settle()
    expect([line(), button('Stop'), document.activeElement]).toEqual(['12 pages', undefined, field()])
    expect(heard()).toEqual(['scan.pdf: The text was read and the document is attached.'])
    await send('What is this?')
    expect(sent(/messages$/)[0].body).toMatchObject({ documents: ['d9'] })
  })

  it('two scans with the same name each show their own page', async () => {
    refuseScan({ pages: 12, model: null })
    on('POST', READ, () => new Promise(() => {}))
    await open()
    await attach('scan.pdf', 'scan.pdf')
    await click('Read the text now')
    await click('Read the text now') // the other one: the first now says "Stop"
    page(idOf(0), 7)
    expect([...host.querySelectorAll('.doc-chip__meta')].map((e) => e.textContent)).toEqual(['Reading page 7 of 12 …', 'Reading the text of 12 pages …'])
  })

  it('reading a scan can be stopped and tried again; a refusal takes the button away', async () => {
    refuseScan({ pages: 1, model: null })
    let left: AbortSignal | undefined
    const answerWith = (reply: (init: RequestInit) => Reply) => {
      const before = fetch
      vi.stubGlobal('fetch', (input: string, init: RequestInit = {}) => (READ.test(input) ? reply(init) : before(input, init)))
    }
    answerWith((init) => new Promise((_, no) => { left = init.signal!; left.addEventListener('abort', () => no(left!.reason)) }))
    await open()
    await attach('scan.pdf')
    await click('Read the text now')
    expect(line()).toBe('Reading the text of 1 page …')
    await click('Stop')
    expect([left!.aborted, why(), !!button('Read the text now')]).toEqual([true, SCAN, true])
    for (const [detail, status] of [['Not enough memory.', 409], ['Longer than the time limit.', 504]] as const) {
      answerWith(() => json({ detail }, status))
      await click('Read the text now')
      expect([why(), !!button('Read the text now')]).toEqual([detail, true])
    }
    answerWith(() => json({ detail: 'No text detected.' }, 422))
    await click('Read the text now')
    expect([why(), button('Read the text now')]).toEqual(['No text detected.', undefined])
  })

  it('downloads the missing text recognition after the click, then reads', async () => {
    refuseScan({ pages: 12, model: { id: 'pp-ocrv6-small', size_bytes: 31_190_469 } })
    const model = { state: 'queued', job: { progress: 0 } as { progress: number; error?: unknown } | null }
    on('POST', /^\/api\/models\/pp-ocrv6-small\/download$/, () => json({ queued: ['pp-ocrv6-small'], model }, 202))
    on('GET', /^\/api\/models\/pp-ocrv6-small$/, () => json(model))
    on('POST', /^\/api\/models\/pp-ocrv6-small\/cancel$/, () => json(model))
    on('POST', READ, () => json({ id: 'd9', name: 'scan.pdf', kind: 'pdf', pages_total: 12, page_count: 12, tokens: 900 }, 201))
    const start = 'Download text recognition (31 MB) and read the text'
    await open()
    await attach('scan.pdf')
    expect(sent(/models/)).toEqual([])
    await click(start)
    expect([line(), heard()]).toEqual(['Waiting for another download …', ['scan.pdf: Waiting for another download …']])
    model.state = 'downloading'
    model.job = { progress: 0.434 }
    await act(async () => { await new Promise((r) => setTimeout(r, 550)) })
    expect([line(), heard()]).toEqual(['Downloading text recognition · 43%', ['scan.pdf: Downloading text recognition …']])
    await click('Stop')
    await act(async () => { await new Promise((r) => setTimeout(r, 550)) })
    // what began here goes away again, and nothing was read
    expect([sent(/cancel$/).length, sent(READ).length, why()]).toEqual([1, 0, SCAN])
    model.state = 'failed'
    model.job = { progress: 0, error: { code: 'disk', message: 'The disk is full.' } }
    await click(start)
    expect([why(), !!button(start)]).toEqual(['The disk is full.', true])
    model.state = 'installed'
    await click(start)
    expect([line(), sent(/download$/).length, sent(READ).length]).toEqual(['12 pages', 3, 1])
  })

  it('says why a scan cannot be read here, without a button', async () => {
    refuseScan(null, SCAN + ' Text recognition reads at most 25 pages, and this PDF has 40.')
    await open()
    await attach('scan.pdf')
    expect(why()).toContain('at most 25 pages')
    expect([...host.querySelectorAll('.doc-chip button')].map((b) => b.getAttribute('aria-label'))).toEqual(['Remove scan.pdf'])
  })

  it('a document attached while an answer runs waits for the next message', async () => {
    let done!: () => void
    on('POST', /c1\/messages$/, () => new Response(new ReadableStream({ start: (c) => { done = () => {
      c.enqueue(new TextEncoder().encode(`id: r1-1\nevent: done\ndata: ${JSON.stringify({ message: A('a3', 'Ok') })}\n\n`))
      c.close()
    } } }), { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    await attach('a.txt')
    await send('Read it')
    expect(attached()).toEqual([])
    await attach('next.txt')
    act(() => done())
    await settle()
    expect(attached()).toEqual(['next.txt'])
  })
})

describe('folders for "Knowledge"', () => {
  const ask = async () => {
    on('POST', /messages$/, () => sse(['done', { message: { id: 'a9' }, stats: {} }]))
    await send('What is in there?')
    return sent(/messages$/).at(-1)!.body
  }

  it('a chat goes on with the folders of its last question', async () => {
    localStorage.setItem('studio.wissen', '1')
    chat = CHAT([Q('q1', 'First', { wissen: [], knowledge_folders: ['f1'] }), A('a1', 'One'), Q('q2', 'No folders'), A('a2', 'Two')])
    await open()
    expect(await ask()).toMatchObject({ wissen: true, folders: ['f1'] })
  })

  it('a removed folder is named and never widens the search to all folders', async () => {
    localStorage.setItem('studio.wissen', '1')
    chat = CHAT([Q('q1', 'First', { wissen: [], knowledge_folders: ['gone'] }), A('a1', 'One')])
    await open()
    expect(host.querySelector('.knowledge-collections summary')?.textContent).toContain('1 folder missing')
    expect(await ask()).toMatchObject({ folders: ['gone'] })
  })
})

describe('a source from the folders', () => {
  const passage = { n: 1, name: 'lease.txt', rel: 'Contracts/lease.txt', pfad: '/home/x/Contracts/lease.txt', folder: 'f1', path: 'lease.txt', zeile: 1, text: 'The deposit is 900 euros.', score: 1 }

  it('opens its file, or says in place why not', async () => {
    HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
    HTMLDialogElement.prototype.close = function () { this.removeAttribute('open') }
    vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(1200)
    chat = CHAT([Q('q1', 'How much?', { wissen: [passage] }), A('a1', 'It is 900 euros [W1].')])
    await open()
    const pill = [...host.querySelectorAll<HTMLElement>('button')].find((b) => b.textContent === '1')!
    const write = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: write } })
    await click('Copy answer')
    expect(write).toHaveBeenLastCalledWith('It is 900 euros [1].\n\nSources\n[1] Contracts/lease.txt, from line 1')
    delete (navigator as { clipboard?: unknown }).clipboard
    pill.focus()
    act(() => pill.click())
    let there = false
    on('GET', /^\/api\/sources\/view\?/, () => there ? json({ name: 'lease.txt', kind: 'txt', size: 9, original: true }) : json({ detail: 'It is not in the shared folder any more.' }, 404))
    on('GET', /^\/api\/sources\/view\/original\?/, () => new Response(passage.text))
    await click('View document')
    expect(document.querySelector('.ps-dialog')!.textContent).toContain('It is not in the shared folder any more.')
    // the settings help only where the folder itself is missing
    expect(document.querySelector('.ps-dialog')!.textContent).not.toContain('Open settings')
    there = true
    await click('View document')
    await settle()
    expect(document.querySelector('.ps-dialog__text')).toBeNull()
    expect(host.querySelector('.dp .dp-mark')!.textContent).toBe(passage.text)
  })

  it('leads to the settings when its folder is not in its place', async () => {
    HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
    HTMLDialogElement.prototype.close = function () { this.removeAttribute('open') }
    chat = CHAT([Q('q1', 'How much?', { wissen: [passage] }), A('a1', 'It is 900 euros [W1].')])
    on('GET', /^\/api\/sources\/view\?/, () => json({ detail: 'This folder is no longer in its place.', code: 'folder_away' }, 409))
    const places: string[] = []
    const note = (e: Event) => places.push((e as CustomEvent<string>).detail)
    window.addEventListener('studio:settings-place', note)
    await open()
    act(() => [...host.querySelectorAll<HTMLElement>('button')].find((b) => b.textContent === '1')!.click())
    await click('View document')
    expect(document.querySelector('.ps-dialog')!.textContent).toContain('This folder is no longer in its place.')
    await click('Open settings')
    window.removeEventListener('studio:settings-place', note)
    expect(places).toEqual(['Knowledge'])
    expect(document.querySelector('.ps-dialog__text')).toBeNull()
  })
})

describe('small things', () => {
  it('a double click branches once', async () => {
    on('POST', /branch/, () => new Promise((done) => setTimeout(() => done(json({ id: 'c2' }, 201)), 20)))
    await open()
    await click('More for this answer')
    await click('Go on in a new chat')
    const b = line('With everything up to here')!
    act(() => b.click())
    act(() => b.click())
    await settle()
    expect(sent(/branch/)).toHaveLength(1)
  })

  it('two windows keep each other\'s saved texts, and removing can be undone', async () => {
    localStorage.setItem('studio.prompts', JSON.stringify(['One', 'Two']))
    await open()
    await choose('Add', 'Templates and skills', 'Saved texts')
    const library = host.querySelector<HTMLElement>('#chat-prompts')!
    expect(library.getAttribute('aria-label')).toBe('Saved texts')
    localStorage.setItem('studio.prompts', JSON.stringify(['Three', 'One', 'Two'])) // another window
    await click('Remove text: One')
    expect(JSON.parse(localStorage.getItem('studio.prompts')!)).toEqual(['Three', 'Two'])
    expect(library.contains(document.activeElement)).toBe(true)
    await click('Undo')
    expect(JSON.parse(localStorage.getItem('studio.prompts')!)).toContain('One')
  })

  it('a saved text has a name, is found, changed in place and stays readable for an older Studio', async () => {
    const stored = (key: string) => JSON.parse(localStorage.getItem(key) ?? 'null')
    const texts = Array.from({ length: 8 }, (_, i) => `Write to customer ${i}`)
    localStorage.setItem('studio.prompts', JSON.stringify(texts))
    await open()
    type(field(), 'Answer like a friend: ')
    await choose('Add', 'Templates and skills', 'Saved texts')
    const library = host.querySelector<HTMLElement>('#chat-prompts')!
    const input = (name: string) => [...library.querySelectorAll('input')].find((i) => (i.getAttribute('aria-label') ?? i.labels![0].textContent) === name)!
    const enter = (el: HTMLElement) => act(() => { el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })) })
    type(input('Short name (optional)'), 'Friend')
    enter(input('Short name (optional)'))
    await settle()
    expect(stored('studio.prompts')).toEqual(['Answer like a friend: ', ...texts])
    expect(stored('studio.promptNames')).toEqual([{ name: 'Friend', text: 'Answer like a friend: ' }])
    expect(library.textContent).toContain('already saved')
    const rows = () => [...library.querySelectorAll('.saved-text')].map((r) => r.textContent)
    type(input('Search saved texts'), 'customer 5')
    expect(rows()).toEqual(['Write to customer 5'])
    await click('Change text: Write to customer 5')
    type(input('Short name (optional)'), 'Five')
    // closed on the way: what was typed waits
    await click('Close the list')
    expect(document.activeElement).toBe(field())
    await choose('Add', 'Templates and skills', 'Saved texts')
    const again = host.querySelector<HTMLElement>('#chat-prompts')!
    expect(again.querySelector('input')!.value).toBe('Five')
    type(again.querySelector('textarea')!, 'Write to customer five')
    enter(again.querySelector('input')!)
    await settle()
    expect(stored('studio.prompts')[6]).toBe('Write to customer five')
    expect(stored('studio.promptNames')).toHaveLength(2)
    expect(document.activeElement!.getAttribute('aria-label')).toBe('Change text: Five')
    await click('Remove text: Five')
    await click('Undo')
    expect(stored('studio.prompts')[6]).toBe('Write to customer five')
    expect(stored('studio.promptNames')).toContainEqual({ name: 'Five', text: 'Write to customer five' })
    expect(sent(/messages$/)).toHaveLength(0)
  })

  it('a model that can use no tools says so, with the way to another one, until the note is closed', async () => {
    const { status } = studio.value as { status: Status }
    studio.value = { ...studio.value, status: { ...status, llm: { state: 'ready', model: 'Small Vision', tools: false } } as Status }
    await open()
    expect(host.textContent).toContain('This model only answers.')
    await click('Choose another model')
    expect(host.querySelector('.pill')!.getAttribute('aria-expanded')).toBe('true')
    await click('Hide this note')
    expect(host.textContent).not.toContain('This model only answers.')
    expect(localStorage.getItem('studio.answersOnly.v1')).toBe('Small Vision')
  })

  it('takes no input in the HTML preview where copying is off', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', '```html\n<p style="user-select:text!important">secret</p>\n```')])
    await open()
    await click('Preview')
    const frame = () => host.querySelector('iframe')!
    expect(frame().hasAttribute('inert')).toBe(false)
    act(() => setCopyOff(true))
    expect(frame().hasAttribute('inert')).toBe(true)
    // the frame cannot scroll then, so the box around it does, also by keyboard
    expect(frame().parentElement!.tabIndex).toBe(0)
  })

  it('offers no copying or printing in Enterprise, and copyText never claims a blocked copy', async () => {
    await open()
    expect(button('Copy answer')).toBeTruthy()
    act(() => setCopyOff(true))
    expect(button('Copy answer')).toBeUndefined()
    await click('Chat actions')
    expect(document.body.textContent).not.toContain('Copy whole chat')
    act(() => setCopyOff(false))

    const block = (e: Event) => { e.stopImmediatePropagation(); e.preventDefault() }
    window.addEventListener('copy', block, true)
    document.execCommand = () => {
      document.activeElement!.dispatchEvent(new Event('copy', { bubbles: true, cancelable: true }))
      return true
    }
    expect(await copyText('secret')).toBe(false)
    window.removeEventListener('copy', block, true)
    expect(await copyText('text')).toBe(true)
  })
})

describe('an unsent message', () => {
  const key = (id: string) => localStorage.getItem('studio.text.chat.' + id)
  const reload = async () => {
    act(() => root.unmount())
    root = createRoot(host)
    await open()
  }

  it('is there again after a reload and leaves nothing behind once it was sent', async () => {
    on('POST', /messages$/, () => sse(['done', { message: A('a3', 'Three') }]))
    await open()
    type(field(), 'half a thought')
    await reload()
    expect(field().value).toBe('half a thought')
    await click('Send')
    expect([field().value, key('c1')]).toEqual(['', null])
  })

  it('leaves the field when it did arrive although the connection broke', async () => {
    on('POST', /messages$/, () => Promise.reject(new TypeError('network')))
    on('GET', /stream/, () => new Promise(() => {}))
    await open()
    const before = chat.messages
    await send('Second') // the same words as an earlier question
    await reload()
    expect(field().value).toBe('Second')
    // Studio has it and still looks for what goes along with it: nothing goes out twice
    chat = CHAT([...before, { role: 'user', content: 'Second' }], { generating: true })
    await reload()
    expect([field().value, host.querySelectorAll('.msg--user').length]).toEqual(['Second', 3])
    expect(button('Send after this answer')).toBeUndefined()
    act(() => host.querySelector('form.composer')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect([sent(/messages$/).length, localStorage.getItem('studio.queue.v1'), field().value]).toEqual([1, null, 'Second'])
    chat = CHAT([...before, Q('q3', 'Second')], { generating: true })
    await reload()
    expect([field().value, key('c1'), localStorage.getItem('studio.text.sent.chat.c1')]).toEqual(['', null, null])
  })

  it('stays when it was changed since, although the earlier form of it arrived', async () => {
    on('POST', /messages$/, () => Promise.reject(new TypeError('network')))
    await open()
    await send('Third')
    type(field(), 'Third, and more')
    chat = CHAT([...chat.messages, Q('q3', 'Third'), A('a3', 'Three')])
    await reload()
    expect(field().value).toBe('Third, and more')
  })

  it('belongs to its chat, and a refusal puts it back there', async () => {
    await open()
    let refuse = (_: Response) => {}
    on('POST', /messages$/, () => new Promise<Response>((ok) => { refuse = ok }))
    await send('for the contracts')
    act(() => api().newChat())
    await settle()
    expect(field().value).toBe('')
    type(field(), 'for the new one')
    refuse(json({ detail: 'Too long.' }, 409))
    await settle()
    expect(field().value).toBe('for the new one')
    expect([key('c1'), key('new')]).toEqual(['for the contracts', 'for the new one'])
  })

  it('goes on in the chat that was just made for it', async () => {
    await open()
    act(() => api().newChat())
    await settle()
    let made = (_: Response) => {}
    on('POST', /^\/api\/chats$/, () => new Promise<Response>((ok) => { made = ok }))
    on('POST', /c2\/messages$/, () => json({ detail: 'Too long.' }, 409))
    await send('first words')
    type(field(), 'and more')
    made(json({ id: 'c2', title: 'New', updated_at: '2026-12-20T09:00:00Z', messages: [] }, 201))
    await settle()
    expect([key('new'), key('c2')]).toEqual([null, 'first words\nand more'])
    expect(field().value).toBe('first words\nand more')
  })

  it('takes what was still being dictated along into the chat that was made for it', async () => {
    await open()
    act(() => api().newChat())
    await settle()
    on('POST', /^\/api\/chats$/, () => json({ id: 'c2', title: 'New', updated_at: '2026-12-20T09:00:00Z', messages: [] }, 201))
    on('POST', /c2\/messages$/, () => sse(['done', { message: A('a9', 'Fine') }]))
    const spoken = dictation.insert
    await send('typed and sent')
    act(() => spoken((now) => now + 'spoken'))
    expect([key('new'), key('c2'), field().value]).toEqual([null, 'spoken', 'spoken'])
    // the next new chat is a new place again
    act(() => api().newChat())
    await settle()
    act(() => dictation.insert(() => 'for the next one'))
    expect([key('new'), key('c2')]).toEqual(['for the next one', 'spoken'])
  })

  it('goes with its chat when that is deleted, here or elsewhere', async () => {
    localStorage.setItem('studio.text.chat.gone', 'of a chat another window deleted')
    on('DELETE', /^\/api\/chats\/c1$/, () => new Response(null, { status: 204 }))
    await open()
    expect(key('gone')).toBeNull()
    type(field(), 'private')
    expect(key('c1')).toBe('private')
    await act(async () => { await api().remove('c1') })
    expect(key('c1')).toBeNull()
  })

  it('counts a started edit as unsaved', async () => {
    await open()
    await click('Edit message')
    expect(anyUnsaved()).toBe(false)
    type(host.querySelector<HTMLTextAreaElement>('.msg--user textarea')!, 'Second, changed')
    expect(anyUnsaved()).toBe(true)
  })
})

describe('how long the model thinks', () => {
  const chip = () => host.querySelector<HTMLButtonElement>('.chip--thinking')!
  const text = () => [...chip().querySelectorAll('.chip-label')].map((e) => e.textContent)
  const items = () => [...host.querySelectorAll<HTMLElement>('[role=menu] [role=menuitemradio]')]
  const frame = () => act(async () => { await new Promise((r) => requestAnimationFrame(r)) })
  const press = (key: string) => act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })) })
  const pick = async (name: string) => {
    act(() => chip().click())
    await frame()
    act(() => items().find((i) => i.querySelector('.menu__label')!.textContent === name)!.click())
  }
  const stored = () => [localStorage.getItem('studio.thinking.v1'), localStorage.getItem('studio.thinking.level.v1')]

  it('is chosen with the keyboard, says so in words and goes with the question', async () => {
    on('POST', /messages$/, () => sse(['done', { message: A('a3', 'Three') }]))
    await open()
    expect([text(), chip().getAttribute('aria-label'), chip().classList.contains('is-on')]).toEqual([['Think'], 'Think: Off', false])
    chip().focus()
    await press('ArrowUp')
    await frame()
    expect(items().map((i) => [i.querySelector('.menu__label')!.textContent, i.getAttribute('aria-checked')])).toEqual([['Off', 'true'], ['Short', 'false'], ['Full', 'false']])
    expect(document.activeElement).toBe(items()[0])
    await press('Escape')
    expect([document.activeElement, stored()]).toEqual([chip(), [null, null]])
    await press('ArrowDown')
    await frame()
    await press('ArrowDown')
    expect(document.activeElement).toBe(items()[1])
    act(() => (document.activeElement as HTMLElement).click())
    // the second text is for a bar without room
    expect([text(), chip().getAttribute('aria-label'), document.activeElement]).toEqual([['Think: short', 'Short'], 'Think: Short', chip()])
    expect(stored()).toEqual(['1', 'short'])
    await send('Third')
    expect(sent(/messages$/).at(-1)!.body).toMatchObject({ thinking: true, thinking_level: 'short' })
    await pick('Off')
    expect(stored()[0]).toBe('0')
    await send('Fourth')
    expect(sent(/messages$/).at(-1)!.body).toMatchObject({ thinking: false, thinking_level: 'off' })
  })

  it.each([['1', null, 'Think: full'], ['1', 'short', 'Think: short'], ['0', 'short', 'Think'], [null, null, 'Think'], ['1', 'medium', 'Think: full']])(
    'reads what is stored: %s and %s', async (on, level, shown) => {
      if (on) localStorage.setItem('studio.thinking.v1', on)
      if (level) localStorage.setItem('studio.thinking.level.v1', level)
      await open()
      expect(text()[0]).toBe(shown)
    })

  it('a persona that thinks does so in full, and "Default" brings the level back', async () => {
    on('GET', /^\/api\/personas$/, () => json({ personas: [{ id: 'code', name: 'Code', prompt: 'x', thinking: true, profile: null }] }))
    on('PATCH', /c1$/, () => json(chat))
    await open()
    await pick('Short')
    await choose('Choose how answers are written: Answer style', 'Persona', 'Code')
    expect(text()[0]).toBe('Think: full')
    await choose('Answer style: Code', 'Persona', 'Default')
    expect(text()[0]).toBe('Think: short')
  })

  it('what a persona sets, and what is changed under it, stays in its chat', async () => {
    on('GET', /^\/api\/personas$/, () => json({ personas: [{ id: 'tax', name: 'Taxes', prompt: 'x', thinking: true, profile: 'praezise' }] }))
    on('PATCH', /c1$/, () => json(chat))
    const chips = () => [text()[0], !!button('Answer style: Precise · Taxes')]
    await open()
    await choose('Choose how answers are written: Answer style', 'Persona', 'Taxes')
    expect(chips()).toEqual(['Think: full', true])
    await pick('Short')
    expect(calls.filter((c) => c.method === 'PATCH').map((c) => c.body)).toEqual([{ persona_id: 'tax' }, { persona_style: { thinking_level: 'short' } }])
    on('POST', /messages$/, () => sse(['done', { message: A('a9', 'Hm') }]))
    await send('Third')
    expect(sent(/c1\/messages$/)[0].body).toMatchObject({ thinking_level: 'short', profile: 'praezise' })

    // a new chat has the person's own choice, also when a persona is tried there
    act(() => current.newChat())
    await settle()
    expect(chips()).toEqual(['Think', false])
    await choose('Choose how answers are written: Answer style', 'Persona', 'Taxes')
    await pick('Off')
    expect(chips()).toEqual(['Think', true])
    chat = { ...chat, persona_id: 'tax', persona_style: { thinking_level: 'short', profile: 'praezise' } }
    act(() => current.selectChat('c1'))
    await settle()
    expect(chips()).toEqual(['Think: short', true])
    expect([localStorage.getItem('studio.thinking.v1'), localStorage.getItem('studio.profile.v1')]).toEqual([null, null])
  })

  it('the bar stays one row while a menu hangs out of it', async () => {
    const width = vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockImplementation(function (this: Element) { return this.querySelector('[role=menu]') ? 500 : 0 })
    try {
      await open()
      const bar = host.querySelector('.composer__bar--chat')!
      act(() => chip().click())
      await frame()
      expect([bar.scrollWidth, bar.hasAttribute('data-tight'), bar.hasAttribute('data-wrap')]).toEqual([500, false, false])
    } finally {
      width.mockRestore()
    }
  })

  it.each([['open chat', true], ['new chat', false]])('a persona that was changed counts at once: %s', async (_, inChat) => {
    let tax = { id: 'tax', name: 'Taxes', prompt: 'x', thinking: true, profile: 'praezise' }
    const style = () => ({ persona_id: 'tax', persona_style: { thinking_level: tax.thinking ? 'full' : 'off', profile: tax.profile } })
    on('GET', /^\/api\/personas$/, () => json({ personas: [tax] }))
    if (inChat) on('GET', /^\/api\/chats\/c1$/, () => json({ ...chat, ...style() }))
    await open()
    if (!inChat) {
      act(() => current.newChat())
      await settle()
      await choose('Choose how answers are written: Answer style', 'Persona', 'Taxes')
    }
    expect([text()[0], !!button('Answer style: Precise · Taxes')]).toEqual(['Think: full', true])
    tax = { ...tax, thinking: false, profile: 'normal' }
    act(() => current.personasChanged([tax as never]))
    await settle()
    expect([text()[0], !!button('Answer style: Taxes')]).toEqual(['Think', true])
  })

  it('says in the answer when Studio kept the thinking short, or could not', async () => {
    chat = CHAT([Q('q1', 'First'), A('a1', 'One', { thinking: 'Hm', stats: { tokens: 1, seconds: 1, thinking_seconds: 20, thinking_cut: true } }),
      Q('q2', 'Second'), A('a2', 'Two', { thinking: 'Hm', stats: { tokens: 1, seconds: 1, thinking_seconds: 50, thinking_unlimited: true } }),
      Q('q3', 'Third'), A('a3', 'Three', { thinking: 'Hm', stats: { tokens: 1, seconds: 1 } })])
    await open()
    expect([...host.querySelectorAll('.think__toggle')].map((b) => b.textContent)).toEqual([
      'Thoughts · 20 s · kept short', 'Thoughts · 50 s · in full, this model cannot keep it short', 'Thoughts'])
  })
})

describe('commands behind the slash', () => {
  beforeEach(() => { Element.prototype.scrollIntoView ??= () => {} }) // jsdom has none
  const field = () => host.querySelector<HTMLTextAreaElement>('#composer-input')!
  const type = (text: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field(), text)
    field().dispatchEvent(new Event('input', { bubbles: true }))
  })
  const press = (key: string) => act(async () => { field().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })) })
  const options = () => [...host.querySelectorAll('[role=option]')].map((o) => o.querySelector('.slash__label')!.textContent)

  it('lists, filters and runs with the keyboard, and sends nothing', async () => {
    localStorage.setItem('studio.prompts', JSON.stringify(['Translate into German: ']))
    await open()
    await type('/')
    expect(options()).toContain('Turn thinking on')
    expect(field().getAttribute('aria-activedescendant')).toBe(host.querySelector('[role=option][aria-selected=true]')!.id)
    await type('/trans')
    expect(options()).toEqual(['Translate into German:'])
    await press('Enter')
    expect(field().value).toBe('Translate into German: ')
    expect(options()).toEqual([])
    expect(sent(/messages$/)).toHaveLength(0)
  })

  it('a skill for the next message is chosen from the menu, and left out again', async () => {
    const skill = (id: string, name: string) => ({ id, name, when: `When it is a ${name}.`, text: 'Do it.', enabled: false })
    on('GET', /^\/api\/skills$/, () => json({ skills: [skill('s1', 'letter'), skill('s2', 'report')] }))
    await open()
    await choose('Add', 'Templates and skills', 'Skill: report')
    expect(host.querySelector('.skill-chosen')!.textContent).toContain('Skill: report')
    await act(async () => { await new Promise((r) => requestAnimationFrame(r)) })
    expect(document.activeElement).toBe(field())
    await choose('Add', 'Templates and skills', 'Skill: report')
    expect(host.querySelector('.skill-chosen')).toBeNull()
  })

  it('leaves paths and text alone, and Escape keeps what was typed', async () => {
    await open()
    await type('/usr/bin')
    expect(options()).toEqual([])
    await type('/')
    await press('Escape')
    expect(options()).toEqual([])
    expect(field().value).toBe('/')
  })
})

describe('an answer as a document', () => {
  const area = () => host.querySelector<HTMLTextAreaElement>('.answer-editor__text')!
  const text = () => host.querySelector('.answer-editor')!.textContent
  const select = (from: number, to: number) => act(() => {
    area().focus()
    area().setSelectionRange(from, to)
    area().dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }))
  })
  const chip = async (name: string) => {
    act(() => [...host.querySelectorAll<HTMLButtonElement>('.answer-editor button')].find((b) => (b.ariaLabel ?? b.getAttribute('aria-label') ?? b.textContent) === name)!.click())
    await settle()
  }
  beforeEach(async () => {
    HTMLDialogElement.prototype.showModal = function () { this.open = true }
    HTMLDialogElement.prototype.close = function () { this.open = false }
    chat = CHAT([Q('q1', 'First'), A('a1', 'The quick fox. The slow snail.')])
    await open()
    await choose('More for this answer', 'Edit as a document')
    await chip('Plain text')
  })

  it('has only the marked passage changed, and only after it was taken over', async () => {
    on('POST', /workspace\/step$/, () => json({ text: '<passage>lazy snail</passage>', truncated: false }))
    expect(text()).toContain('Whole text.')
    select(20, 28) // "low snai"
    expect(text()).toContain('Only this passage:“slow snail”')
    await chip('Shorter')
    const [step] = sent(/workspace\/step$/)
    expect(step.body!.text).toBe('The quick fox. The <passage>slow snail</passage>.')
    expect(step.body!.instruction).toContain('Make it clearly shorter')
    expect(step.body!.profile).toBe('praezise') // no penalty for words that come again: it makes the model invent some
    // first as it will look, the comparison only on request
    expect(host.querySelector('.answer-editor__offer')!.textContent).toBe('lazy snail')
    expect(host.querySelector('.answer-editor .diff')).toBeNull()
    await chip('Differences')
    expect(host.querySelector('.answer-editor .diff')!.textContent).toContain('lazy')
    await chip('Discard')
    expect(area().value).toBe('The quick fox. The slow snail.')
    select(19, 29)
    await chip('Simpler')
    await chip('Use this change')
    expect(area().value).toBe('The quick fox. The lazy snail.')
    await chip('Undo')
    expect(area().value).toBe('The quick fox. The slow snail.')
  })

  it('names the numbers of a suggestion that are neither in the text nor in the wish', async () => {
    const note = () => host.querySelector('.answer-editor__check')
    on('POST', /workspace\/step$/, () => json({ text: 'The quick fox came on May 3, 2026 at 5 pm.', truncated: false }))
    await chip('More formal')
    expect(note()!.textContent).toBe('Check the numbers. Not in your text: 3 · 2026 · 5')
    const take = [...host.querySelectorAll('.answer-editor button')].find((b) => b.textContent === 'Use this change')!
    expect(take.getAttribute('aria-describedby')).toBe(note()!.id)
    await chip('Discard')
    expect(note()).toBeNull()
    type(host.querySelector<HTMLInputElement>('.answer-editor__row input')!, 'Say that it came on May 3, 2026 at five')
    await chip('Change')
    expect(host.querySelector('.answer-editor__offer')).not.toBeNull()
    expect(note()).toBeNull()
    expect(sent(/workspace\/step$/)[1].body!.instruction).toContain('Say that it came on May 3, 2026 at five')
  })

  it('says when a number or the only negation is gone, but not when the person asked freely', async () => {
    const notes = () => [...host.querySelectorAll('.answer-editor__check p')].map((p) => p.textContent)
    const reply = (text: string) => on('POST', /workspace\/step$/, () => json({ text, truncated: false }))
    type(area(), 'You must not cancel before May 14.')
    reply('You must cancel in May.')
    await chip('Shorter')
    expect(notes()).toEqual(['Check the numbers. Gone now: 14', 'Check the meaning. A negation is missing now: “not”'])
    await chip('Discard')
    reply('Do not cancel before May 14.')
    await chip('Shorter')
    expect(notes()).toEqual([])
    await chip('Discard')
    reply('Cancel.')
    type(host.querySelector<HTMLInputElement>('.answer-editor__row input')!, 'Turn it around, without the date')
    await chip('Change')
    expect(host.querySelector('.answer-editor__offer')).not.toBeNull()
    expect(notes()).toEqual([])
    await chip('Use this change')
    reply('Never cancel.')
    await chip('Shorter')
    expect(notes()).toEqual(['Check the meaning. A negation is new: “Never”'])
  })

  describe('has the model compare its simpler version with the passage', () => {
    const [passage, first] = ['Pay Ann only if Ben agrees.', 'Pay Ann. Ben must agree.']
    const notes = () => [...host.querySelectorAll('.answer-editor__check p')].map((p) => p.textContent)
    const unsure = ['Check the meaning. The chat model could not confirm that the suggestion says the same.', 'Check the meaning. Perhaps no longer a condition: “only if Ben agrees”']
    const taken = async () => {
      await chip('Use this change')
      return area().value
    }
    /** The first request gets `first`, the second one `reply`. */
    const answers = (reply: () => Response | Promise<Response>) => {
      type(area(), passage)
      select(0, 0)
      on('POST', /workspace\/step$/, (call) => String(call.body!.instruction).includes('two versions') ? reply() : json({ text: first, truncated: false }))
    }

    it('and takes the corrected one', async () => {
      answers(() => json({ text: 'old: pay Ann only if Ben agrees | new: pay Ann, Ben must agree | different\n<wrong>Pay Ann. Ben must agree.</wrong>\n<right>Pay Ann if Ben agrees.</right>', truncated: false }))
      await chip('Simpler')
      expect(sent(/workspace\/step$/)[1].body).toMatchObject({ text: `<old>${passage}</old>\n<new>${first}</new>\n<look>\n- only if Ben agrees\n</look>`, profile: 'praezise' })
      expect(notes()).toEqual([])
      expect(await taken()).toBe('Pay Ann if Ben agrees.')
    })

    it('first makes one sentence of a condition that stands apart, and warns if it stays behind a "not"', async () => {
      const apart = 'Do not pay Ann. This is only if Ben agrees.'
      const whole = 'Do not pay Ann, unless Ben agrees.'
      const reply = (joined: string) => on('POST', /workspace\/step$/, ({ body }) => {
        const asked = String(body!.instruction)
        return json({ text: asked.includes('two versions') ? '<none/>' : asked.includes('with its number') ? joined : apart, truncated: false })
      })
      type(area(), 'Never pay Ann unless Ben agrees.')
      reply(`<1>${whole}</1>`)
      await chip('Simpler')
      const [, join, compare] = sent(/workspace\/step$/)
      expect(join.body!.text).toBe(`<old>Never pay Ann unless Ben agrees.</old>\n<1>${apart}</1>`)
      expect(compare.body!.text).toBe(`<old>Never pay Ann unless Ben agrees.</old>\n<new>${whole}</new>`)
      expect(notes()).toEqual([])
      await chip('Discard')
      reply('<1>Ben must agree.</1>')
      await chip('Simpler')
      expect(sent(/workspace\/step$/)[5].body!.text).toContain(`<new>${apart}</new>\n<look>\n`)
      expect(notes()).toContain('Check the meaning. This condition may belong to the wrong sentence: “This is only if Ben agrees.”')
      expect(await taken()).toBe(apart)
    })

    it('warns when a "may" became a "must", and offers no text that is the old one', async () => {
      type(area(), 'The tenant may pay the deposit in three instalments.')
      const reply = (text: string) => on('POST', /workspace\/step$/, ({ body }) => json({ text: String(body!.instruction).includes('two versions') ? '<none/>' : text, truncated: false }))
      reply('The tenant must pay the deposit in three parts.')
      await chip('Simpler')
      expect(sent(/workspace\/step$/)[1].body!.text).toContain('<look>\n- The tenant must pay the deposit in three parts.\n</look>')
      expect(notes()).toEqual(['Check the meaning. Perhaps what somebody may, must or must not do has changed here: “The tenant must pay the deposit in three parts.”'])
      await chip('Discard')
      reply('The tenant may pay the deposit in three instalments.')
      await chip('Simpler')
      expect(text()).toContain('found no simpler version that says the same')
    })

    it('and says so when that gave nothing to go by', async () => {
      for (const reply of [
        () => json({ text: first, truncated: false }),
        () => json({ text: '<none/>', truncated: true }),
        () => json({ text: '<wrong>Pay Bob.</wrong><right>Pay Ann.</right>', truncated: false }),
        () => json({ detail: 'The model is busy.' }, 409),
      ]) {
        answers(reply)
        await chip('Simpler')
        expect(notes()).toEqual(unsure)
        expect(text()).not.toContain('busy')
        expect(await taken()).toBe(first)
      }
    })

    it('and suggests nothing if only the old words come back', async () => {
      answers(() => json({ text: `<wrong>${first}</wrong><right>${passage}</right>`, truncated: false }))
      await chip('Simpler')
      expect(text()).toContain('found no simpler version that says the same')
      expect(area().value).toBe(passage)
    })

    it('but not without end, and not after Stop', async () => {
      let gone = 0
      const before = fetch
      vi.stubGlobal('fetch', (input: string, init: RequestInit = {}) => !String(init.body).includes('two versions') ? before(input, init)
        : new Promise<Response>((_, no) => init.signal!.addEventListener('abort', () => { gone++; no(init.signal!.reason) })))
      answers(() => json({}))
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
      try {
        act(() => [...host.querySelectorAll<HTMLButtonElement>('.answer-editor button')].find((b) => b.textContent === 'Simpler')!.click())
        await act(async () => { await vi.advanceTimersByTimeAsync(19_000) })
        expect(text()).toContain('is comparing the meaning')
        await act(async () => { await vi.advanceTimersByTimeAsync(2_000) })
      } finally {
        vi.useRealTimers()
      }
      expect([gone, notes()]).toEqual([1, unsure])
      expect(await taken()).toBe(first)
      answers(() => json({}))
      await chip('Simpler')
      await chip(' Stop')
      expect(gone).toBe(2)
      expect(area().value).toBe(passage)
      expect(host.querySelector('.answer-editor__error')).toBeNull()
    })
  })

  it('changes nothing when the passage broke off, was empty or failed', async () => {
    for (const [reply, say] of [
      [() => json({ text: 'lazy', truncated: true }), 'stopped in the middle'],
      [() => json({ text: '  ', truncated: false }), 'gave no text'],
      [() => json({ detail: 'The model is busy.' }, 409), 'The model is busy.'],
    ] as [() => Response, string][]) {
      on('POST', /workspace\/step$/, reply)
      await chip('Shorter')
      expect(text()).toContain(say)
      expect(area().value).toBe('The quick fox. The slow snail.')
    }
  })

  it('saves what was written by hand, and asks before it is thrown away', async () => {
    type(area(), 'Mine')
    expect(anyUnsaved()).toBe(true)
    await chip('Cancel')
    expect(area().value).toBe('Mine')
    await chip('Keep editing')
    on('PATCH', /messages\/a1$/, (call) => {
      chat = CHAT([Q('q1', 'First'), A('a1', String(call.body!.content), { edited_at: '2026-12-25T10:00:00Z' })])
      return json(chat)
    })
    await chip('Save')
    expect(calls.find((c) => c.method === 'PATCH')).toMatchObject({ path: '/api/chats/c1/messages/a1', body: { content: 'Mine' } })
    expect(host.querySelector('.answer-editor__text')).toBeNull()
    expect(host.textContent).toMatch(/Mine.*edited/s)
    expect(anyUnsaved()).toBe(false)
  })

  it('opens as it will look, and what is written on the page is saved as Markdown', async () => {
    await chip('Formatted')
    const page = () => host.querySelector<HTMLElement>('.rich')!
    const cursor = (node: Node, from: number, to = from) => act(() => {
      page().focus()
      getSelection()!.setBaseAndExtent(node, from, node, to)
      document.dispatchEvent(new Event('selectionchange'))
    })
    const write = (node: Node, words: string) => act(() => {
      node.nodeValue = words
      node.parentElement!.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }))
    })
    expect(page().innerHTML).toBe('<p>The quick fox. The slow snail.</p>')
    cursor(page().firstChild!.firstChild!, 19, 29)
    expect(text()).toContain('Only this passage:“slow snail”')
    cursor(page().firstChild!.firstChild!, 3)
    act(() => {
      const kind = host.querySelector<HTMLSelectElement>('.rich-bar select')!
      kind.value = 'h2'
      kind.dispatchEvent(new Event('change', { bubbles: true }))
    })
    expect(page().innerHTML).toBe('<h2>The quick fox. The slow snail.</h2>')
    write(page().firstChild!.firstChild!, 'Animals')
    await chip('Insert a table')
    expect(page().querySelectorAll('th')).toHaveLength(3)
    write(page().querySelector('th')!.appendChild(document.createTextNode('')), 'Name')
    await chip('Delete column')
    await chip('Undo')
    expect(page().querySelectorAll('th')).toHaveLength(3)
    await chip('Redo')
    expect(page().querySelectorAll('th')).toHaveLength(2)
    await chip('Undo')
    await chip('Plain text')
    expect(area().value).toBe('## Animals\n\n| Name |  |  |\n| --- | --- | --- |\n|  |  |  |\n|  |  |  |')
    on('PATCH', /messages\/a1$/, (call) => json(CHAT([Q('q1', 'First'), A('a1', String(call.body!.content))])))
    await chip('Save')
    expect(calls.find((c) => c.method === 'PATCH')!.body!.content).toContain('## Animals')
    expect(document.body.textContent).toContain('stays as an earlier answer')
  })

  it('keeps a new line made with Shift and Enter', async () => {
    await chip('Formatted')
    const page = host.querySelector<HTMLElement>('.rich')!
    const words = page.firstChild!.firstChild!
    act(() => {
      page.focus()
      getSelection()!.setBaseAndExtent(words, 14, words, 14)
      expect(page.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, cancelable: true, inputType: 'insertLineBreak' }))).toBe(false)
    })
    await chip('Plain text')
    expect(area().value).toBe('The quick fox.\\\nThe slow snail.')
  })

  it('stays open with its text when saving fails', async () => {
    type(area(), 'Mine')
    on('PATCH', /messages\/a1$/, () => json({ detail: 'The disk is full.' }, 507))
    await chip('Save')
    expect(text()).toContain('The disk is full.')
    expect(area().value).toBe('Mine')
  })
})

describe('a temporary chat', () => {
  it('is made as one, writes its unsent text nowhere, and can be kept', async () => {
    on('POST', /^\/api\/chats$/, () => json({ id: 'c9', title: '', temporary: true, updated_at: '2026-12-25T08:00:00Z', messages: [] }))
    on('GET', /^\/api\/chats\/c9$/, () => json({ id: 'c9', title: 'Secret', temporary: true, updated_at: '2026-12-25T08:00:00Z', messages: [Q('q1', 'Secret'), A('a1', 'Fine')] }))
    on('POST', /c9\/messages$/, () => sse(['start', { user_message_id: 'q1' }], ['token', { text: 'Fine' }], ['done', { message_id: 'a1' }]))
    on('POST', /c9\/behalten$/, () => json({ id: 'c9', title: 'Secret', messages: [] }))
    await open()
    act(() => api().newChat())
    await settle()
    await click('Temporary')
    type(field(), 'Secret')
    expect(JSON.stringify({ ...localStorage })).not.toContain('Secret')
    await click('Send')
    expect(sent(/^\/api\/chats$/)[0].body).toMatchObject({ temporary: true })
    type(field(), 'More of the Secret')
    expect(JSON.stringify({ ...localStorage })).not.toContain('Secret')
    await click('Keep this chat')
    expect(sent(/c9\/behalten$/)).toHaveLength(1)
    expect(field().value).toBe('More of the Secret')
    expect(JSON.stringify({ ...localStorage })).toContain('More of the Secret')
    expect(button('Keep this chat')).toBeUndefined()
  })
})

describe('the document panel', () => {
  const DOC = { id: 'd1', name: 'Terms.txt', kind: 'txt', tokens: 5, original: true }
  beforeEach(() => {
    vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(1200)
    chat = CHAT([Q('q1', 'Read this', { documents: [DOC] }), A('a1', 'One')])
    on('GET', /^\/api\/chats\/c1\/dokumente\/d1\/original$/, () => new Response('The terms, as they are'))
    on('GET', /office\/xlsx\/tabellen/, () => json({ sheets: [], styles: [], truncated: false, omitted: [] }))
    on('GET', /office\/docx/, () => json({ detail: 'No Word file today.' }, 500))
  })
  afterEach(() => vi.restoreAllMocks())
  const panel = () => host.querySelector('.dp:not(.is-closing)')

  it('opens a sent document as it is and closes with the chat', async () => {
    on('GET', /^\/api\/chats\/c2$/, () => json({ ...CHAT([]), id: 'c2' }))
    await open()
    act(() => host.querySelector<HTMLElement>('.msg-doc')!.click())
    await settle()
    expect(panel()!.textContent).toContain('The terms, as they are')
    act(() => api().selectChat('c2'))
    await settle()
    expect(panel()).toBeNull()
  })

  it('says which pages of a long document a question got, and opens the one a later question brought', async () => {
    const LONG = { ...DOC, name: 'Manual.pdf', kind: 'pdf', original: false, truncated: true, by_question: true, pages_total: 120, page_count: 40 }
    chat = CHAT([Q('q1', 'What is error E17?', { documents: [{ ...LONG, read: [...Array(38).keys(), 77, 78].map((n) => n + 1) }] }), A('a1', 'One')])
    on('GET', /^\/api\/chats\/c1\/dokumente\/d1$/, () => json({ ...LONG, read: [1, 118], pages: [{ n: 1, text: 'Start' }, { n: 118, text: 'Three years' }] }))
    on('POST', /messages$/, () => new Response(new ReadableStream({ start: (c) => c.enqueue(new TextEncoder().encode(
      `id: r1-1\nevent: documents\ndata: ${JSON.stringify({ documents: [], document_parts: [{ id: 'd1', name: 'Manual.pdf', kind: 'pdf', pages_total: 120, read: [118] }] })}\n\n`)) }), { headers: { 'content-type': 'text/event-stream' } }))
    await open()
    const cards = () => [...host.querySelectorAll('.msg-doc')].map((c) => c.textContent)
    expect(cards()).toEqual(['Manual.pdf120 pages · read: p. 1–38, 78–79'])
    await send('How long is the warranty?')
    expect(cards()[1]).toBe('Manual.pdfalso read: p. 118')
    act(() => host.querySelectorAll<HTMLElement>('.msg-doc')[1].click())
    await settle()
    expect(panel()!.textContent).toContain('Three years')
  })

  it.each([
    ['pdf', 120, 120, 'read the beginning of every part'],
    ['pdf', 120, 51, 'read the beginning of 51 of 120 pages'],
    ['pptx', 90, 45, 'read the beginning of 45 of 90 slides'],
  ])('says of how many pages a question about the whole got something: %s %i %i', async (kind, pages_total, page_count, says) => {
    const doc = { ...DOC, name: `Long.${kind}`, kind, original: false, truncated: true, by_question: true, pages_total, page_count, read: [1] }
    chat = CHAT([Q('q1', 'Summarize it', { documents: [doc] }), A('a1', 'One')])
    await open()
    expect(host.querySelector('.msg-doc')!.textContent).toContain(says)
  })

  it('stays open when the first message gives a new chat its id', async () => {
    on('POST', /^\/api\/chats$/, () => json({ id: 'c3', title: 'New', updated_at: '2026-12-20T09:00:00Z', messages: [] }, 201))
    on('GET', /^\/api\/chats\/c3$/, () => json({ ...CHAT([Q('n1', 'Read', { documents: [DOC] }), A('n2', 'Ok')]), id: 'c3' }))
    on('POST', /c3\/messages$/, () => sse(['done', { message: A('n2', 'Ok') }]))
    on('POST', /^\/api\/dokumente/, () => json(DOC, 201))
    on('GET', /^\/api\/dokumente\/d1\/original$/, () => new Response('The terms, as they are'))
    await open()
    act(() => api().newChat())
    await settle()
    const input = host.querySelector<HTMLInputElement>('.composer input[type=file]')!
    Object.defineProperty(input, 'files', { configurable: true, value: [new File(['x'], 'Terms.txt', { type: 'text/plain' })] })
    act(() => void input.dispatchEvent(new Event('change', { bubbles: true })))
    await settle()
    act(() => host.querySelector<HTMLElement>('button.doc-chip__open')!.click())
    await settle()
    expect(panel()!.textContent).toContain('The terms, as they are')
    await send('Read')
    expect(api().activeId).toBe('c3')
    expect(panel()!.textContent).toContain('The terms, as they are')
  })

  it('closes when the attached document it shows is removed, not for another one', async () => {
    let n = 0
    on('POST', /^\/api\/dokumente/, () => json({ ...DOC, id: `n${++n}`, name: `${n}.txt` }, 201))
    on('DELETE', /^\/api\/dokumente/, () => new Response(null, { status: 204 }))
    on('GET', /^\/api\/dokumente\/n1\/original$/, () => new Response('The terms, as they are'))
    await open()
    const input = host.querySelector<HTMLInputElement>('.composer input[type=file]')!
    Object.defineProperty(input, 'files', { configurable: true, value: ['1.txt', '2.txt'].map((name) => new File(['x'], name, { type: 'text/plain' })) })
    act(() => void input.dispatchEvent(new Event('change', { bubbles: true })))
    await settle()
    act(() => host.querySelector<HTMLElement>('button.doc-chip__open')!.click())
    await settle()
    await click('Remove 2.txt')
    expect(panel()!.textContent).toContain('The terms, as they are')
    await click('Remove 1.txt')
    expect(panel()).toBeNull()
  })

  it('shows an answer as a file, asked for that answer only', async () => {
    await open()
    await click('Open as document')
    expect(calls.some((c) => c.path === '/api/chats/c1/messages/a1/office/docx?lang=en')).toBe(true)
    expect(panel()!.textContent).toContain('Answer from “Contracts”')
    expect(panel()!.textContent).toContain('No Word file today.')
  })
})
