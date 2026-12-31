// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { ResearchState } from '../api/sources'
import type { Chat, KnowledgeStatus, Projekt, Status } from '../api/types'
import { chatDraft, draftOf } from '../lib/drafts'
import { useChats } from '../state/chats'
import { ChatSettings } from './ChatSettings'
import { ChatView } from './ChatView'
import { useComposerSources } from './ComposerSources'
import { ProjektDialog, ProjektSwitch, projekteChanged } from './Projects'
import { ToastProvider } from './ui'

/* Files and earlier chats for a question, research, suggested notes, and folders and notes of a
   project, against a small fake server. */

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({
  ...(await original<typeof import('../state/studio')>()),
  useStudio: () => studio.value,
}))

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

type Call = { method: string; path: string; body: Record<string, unknown> | null }
let calls: Call[]
let routes: { method: string; path: RegExp; reply: (call: Call) => Response | Promise<Response> }[]
let host: HTMLDivElement
let root: Root
let projekte: Projekt[]

const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'content-type': 'application/json' } })
const part = (id: number, name: string, data: unknown) => `id: r1-${id}\nevent: ${name}\ndata: ${JSON.stringify(data)}\n\n`
const sse = (...events: [string, unknown][]) =>
  new Response(events.map(([name, data], i) => part(i + 1, name, data)).join(''), { headers: { 'content-type': 'text/event-stream' } })
const on = (method: string, path: RegExp, reply: (call: Call) => Response | Promise<Response>) => routes.unshift({ method, path, reply })
const sent = (method: string, path: RegExp) => calls.filter((c) => c.method === method && path.test(c.path))

const Q = (id: string, content: string, more = {}) => ({ id, role: 'user', content, ...more })
const A = (id: string, content: string, more = {}) => ({ id, role: 'assistant', content, ...more })
const HOUSE = { id: 'p-1', name: 'House', kontext: '', stil: '', chats: 0, bilder: 0, folders: ['f1'], knowledge: true } as unknown as Projekt
const DONE = { stats: { finish_reason: 'stop' } }
let chat: Chat
let stored: Record<string, Chat>

const nothing = () => {}
let shown: ReturnType<typeof useChats>
function View() {
  shown = useChats(true, 'c1')
  return <ChatView chats={shown} active onOpenDrawer={nothing} drawerOpen={false} showMenuButton={false} onUsePrompt={nothing} onNewChat={nothing} composerFocus={0} incoming={null} />
}
const settle = (rounds = 12) => act(async () => { for (let i = 0; i < rounds; i++) await new Promise((r) => setTimeout(r, 5)) })
async function show(node: ReactNode = <View />) {
  act(() => root.render(<ToastProvider>{node}</ToastProvider>))
  await settle()
}
const field = () => host.querySelector<HTMLTextAreaElement>('#composer-input')!
async function type(el: HTMLInputElement | HTMLTextAreaElement, value: string, wait = 12) {
  act(() => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await settle(wait)
}
const name = (b: Element) => (b.getAttribute('aria-label') ?? b.textContent ?? '').trim()
const find = (selector: string, text: string | RegExp) =>
  [...document.querySelectorAll<HTMLElement>(selector)].find((b) => (typeof text === 'string' ? name(b) === text : text.test(name(b))))
async function click(text: string | RegExp, selector = 'button') {
  const b = find(selector, text)
  if (!b) throw new Error(`no ${selector} ${String(text)}: ${[...document.querySelectorAll(selector)].map(name).join(' | ')}`)
  act(() => b.click())
  await settle()
}
async function pick(select: HTMLSelectElement, value: string) {
  act(() => {
    select.value = value
    select.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await settle()
}
const press = async (key: string) => {
  act(() => { field().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })) })
  await settle()
}

beforeEach(() => {
  localStorage.clear()
  calls = []
  routes = []
  projekte = [HOUSE]
  chat = { id: 'c1', title: 'Contracts', updated_at: '2026-12-20T08:00:00Z', messages: [Q('q1', 'First'), A('a1', 'One')] } as unknown as Chat
  stored = {}
  studio.value = {
    connection: 'live', runPromptHelper: nothing, helper: { target: 'chat', running: false, phase: 'idle', note: null, error: null },
    chatHelper: null, cancelPromptHelper: nothing, dismissHelperResult: nothing, jobs: [], images: [], view: { projekt: null }, setView: nothing,
    status: { llm: { state: 'ready' }, leerlauf: { wissen: { available: true, folders: 2, files: 3, chunks: 9 } } } as unknown as Status,
  }
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  Element.prototype.scrollTo = () => {}
  Element.prototype.scrollIntoView = () => {}
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open') }
  vi.stubGlobal('CSS', { escape: (s: string) => s })
  vi.stubGlobal('fetch', async (input: string, init: RequestInit = {}) => {
    const call: Call = { method: (init.method ?? 'GET').toUpperCase(), path: String(input), body: typeof init.body === 'string' ? JSON.parse(init.body) : null }
    calls.push(call)
    const route = routes.find((r) => r.method === call.method && r.path.test(call.path))
    return route ? route.reply(call) : json({ detail: `no fake for ${call.method} ${call.path}` }, 500)
  })
  on('GET', /^\/api\/chats$/, () => json([{ id: 'c1', title: 'Contracts', updated_at: '2026-12-20T08:00:00Z', projekt_id: chat.projekt_id }]))
  on('GET', /^\/api\/chats\/(\w+)$/, (c) => { const id = c.path.split('/').pop()!; return json(id === 'c1' ? chat : (stored[id] ?? { detail: 'gone' }), id === 'c1' || stored[id] ? 200 : 404) })
  on('GET', /^\/api\/personas$/, () => json({ personas: [] }))
  on('GET', /^\/api\/projekte/, () => json({ projekte }))
  on('GET', /^\/api\/wissen$/, () => json({ ordner: [{ id: 'f1', name: 'Contracts', anzeige: '~/Contracts' }, { id: 'f2', name: 'Private', anzeige: '~/Private' }] }))
  on('GET', /^\/api\/sources\/search/, () => json({
    files: [{ folder: 'f1', path: 'lease.pdf', name: 'lease.pdf', rel: 'Contracts/lease.pdf', size: 9, cloud: false }],
    chats: [{ id: 'k1', title: 'Deposit', updated_at: '2026-12-19T08:00:00Z' }], folders: true, more: { files: 0, chats: 0 }, reading: false, available: true,
  }))
  projekteChanged()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

describe('files and earlier chats with @', () => {
  const FILE = { id: 'd1', name: 'lease.pdf', kind: 'pdf', chars: 400, tokens: 100 }

  it('reads the file on the server and sends it like an attached document', async () => {
    on('POST', /^\/api\/sources\/files$/, () => json(FILE, 201))
    on('POST', /messages$/, () => sse(['done', DONE]))
    await show()
    await type(field(), 'What does @lea', 40)
    await press('Enter')
    expect(sent('POST', /sources\/files$/)[0].body).toEqual({ folder: 'f1', path: 'lease.pdf' })
    expect(host.querySelector('.composer__docs')!.textContent).toContain('lease.pdf')
    await type(field(), 'What does lease.pdf say?')
    await click('Send')
    expect(sent('POST', /messages$/)[0].body).toMatchObject({ content: 'What does lease.pdf say?', documents: ['d1'] })
  })

  it('says why a file cannot be read', async () => {
    on('POST', /^\/api\/sources\/files$/, () => json({ detail: 'This file is no longer in the folder.' }, 404))
    await show()
    await type(field(), '@lea', 40)
    await press('Enter')
    expect(document.body.textContent).toContain('This file is no longer in the folder.')
  })

  it('attaches a file copied in its folder, not only a picture', async () => {
    on('POST', /^\/api\/dokumente\?name=/, () => json(FILE, 201))
    await show()
    const paste = new Event('paste', { bubbles: true, cancelable: true })
    Object.assign(paste, { clipboardData: { files: [new File(['%PDF-'], 'lease.pdf', { type: 'application/pdf' })] } })
    act(() => { field().dispatchEvent(paste) })
    await settle()
    expect(paste.defaultPrevented).toBe(true)
    expect(host.querySelector('.composer__docs')!.textContent).toContain('lease.pdf')
    const words = new Event('paste', { bubbles: true, cancelable: true })
    Object.assign(words, { clipboardData: { files: [] } })
    act(() => { field().dispatchEvent(words) })
    expect(words.defaultPrevented).toBe(false)
  })

  it('takes a chat along, keeps it with the unsent message and shows it on the question', async () => {
    on('POST', /messages$/, () => sse(['done', DONE]))
    stored.k1 = { id: 'k1', title: 'Deposit', messages: [] } as unknown as Chat
    await show()
    await type(field(), '@dep', 40)
    await press('ArrowUp')
    await press('Enter')
    expect(host.querySelector('.composer__docs')!.textContent).toContain('Deposit')
    expect(draftOf('files.chats.' + chatDraft('c1'))).toContain('k1')
    await type(field(), 'How much was it?')
    await click('Send')
    expect(sent('POST', /messages$/)[0].body).toMatchObject({ content: 'How much was it?', chat_sources: ['k1'] })
    expect(host.querySelector('.composer__docs')).toBeNull()
    const card = [...host.querySelectorAll('.msg-doc')].at(-1)!
    expect(card.textContent).toContain('Deposit')
    expect(card.textContent).toMatch(/Chat · \S/)
    act(() => (card as HTMLButtonElement).click())
    await settle()
    expect(shown.activeId).toBe('k1')
  })

  it('brings the chat back into the field when the message is refused', async () => {
    on('POST', /messages$/, () => json({ detail: 'The chat is full.' }, 409))
    await show()
    await type(field(), '@dep', 40)
    await press('ArrowUp')
    await press('Enter')
    await type(field(), 'How much was it?')
    await click('Send')
    expect(host.querySelector('.composer__docs')!.textContent).toContain('Deposit')
    expect(field().value).toBe('How much was it?')
  })

  it('opens a deleted chat not at all, but says so', async () => {
    chat = { ...chat, messages: [Q('q1', 'First', { chat_sources: [{ id: 'k9', title: 'Old', truncated: true }] }), A('a1', 'One')] } as unknown as Chat
    await show()
    expect(host.querySelector('.msg-doc')!.textContent).toContain('shortened')
    act(() => host.querySelector<HTMLButtonElement>('.msg-doc')!.click())
    await settle()
    expect(shown.activeId).toBe('c1')
    expect(document.body.textContent).toContain('This chat no longer exists.')
  })
})

describe('research', () => {
  const STATE = (more: Partial<ResearchState> = {}): ResearchState => ({
    state: 'running', step: 'search', round: 1, rounds: 3, questions: [{ text: 'How high is the rent?', round: 1, found: 4 }, { text: 'Since when?', round: 1, found: null }],
    found: 4, files: 2, notes: '', open: [], ...more,
  })

  it('is chosen in the + menu for one question and shows each step', async () => {
    let more: ReadableStreamDefaultController<Uint8Array>
    const text = new TextEncoder()
    on('POST', /messages$/, () => new Response(new ReadableStream<Uint8Array>({ start: (c) => { more = c } }), { headers: { 'content-type': 'text/event-stream' } }))
    await show()
    await click('Add')
    await click(/^Research thoroughly/, '[role=menuitem]')
    expect(host.querySelector('.skill-chosen')!.textContent).toContain('Research thoroughly')
    await type(field(), 'What about the rent?')
    await click('Send')
    expect(sent('POST', /messages$/)[0].body).toMatchObject({ research: true })
    // it counts for this one question
    expect(host.querySelector('.skill-chosen')).toBeNull()
    expect(host.querySelector('.research [role=status]')!.textContent).toBe('Planning the searches …')

    act(() => more.enqueue(text.encode(part(1, 'research', STATE()))))
    await settle()
    expect(host.querySelector('.research [role=status]')!.textContent).toBe('Searching your folders, round 1 of at most 3 …')
    expect([...host.querySelectorAll('.research__list li')].map((l) => l.textContent)).toEqual(['How high is the rent?4 passages', 'Since when?'])

    act(() => {
      more.enqueue(text.encode(part(2, 'research', STATE({ state: 'done', step: undefined, seconds: 65, notes: '- 840 euros [W1]', open: ['Since when?'] })) + part(3, 'token', { text: 'It is 840 euros.' }) + part(4, 'done', DONE)))
      more.close()
    })
    await settle(20)
    expect(host.querySelector('.research')).toBeNull()
    expect(host.querySelector('.research__toggle')!.textContent).toContain('Researched: 1 search, 4 passages in 2 files')
    act(() => host.querySelector<HTMLButtonElement>('.research__toggle')!.click())
    expect(host.querySelector('.research--detail')!.textContent).toContain('840 euros')
    expect(host.querySelector('.research--detail')!.textContent).toContain('Still open')
  })

  it('writes the report from what a stopped one found', async () => {
    chat = { ...chat, messages: [Q('q1', 'What about the rent?', { research: STATE({ state: 'stopped' }) })] } as unknown as Chat
    on('POST', /regenerate$/, () => {
      chat = { ...chat, messages: [...chat.messages, A('a1', 'It is 840 euros.')] } as unknown as Chat
      return sse(['token', { text: 'It is 840 euros.' }], ['done', DONE])
    })
    await show()
    expect(host.querySelector('.msg-lost')).toBeNull()
    expect(host.querySelector('.research__toggle')!.textContent).toContain('Research stopped')
    await click('Write the report from this')
    expect(sent('POST', /regenerate$/)).toHaveLength(1)
    expect(host.querySelector('.msg--ai')!.textContent).toContain('It is 840 euros.')
  })

  it('does not follow the first question into its new chat', async () => {
    let refs: ReturnType<typeof useComposerSources>
    const input = { current: null }
    const Probe = ({ here }: { here: string }) => {
      refs = useComposerSources({ here, text: '', setText: nothing, input, chatId: null, disabled: false, knowledge: { available: true, folders: 1 } as KnowledgeStatus, onFile: nothing })
      return null
    }
    await show(<Probe here="chat.new" />)
    act(() => refs.plus.find((e) => e.key === 'research')!.onSelect())
    expect(refs!.research).toBe(true)
    // sending: both from the same render, as in `submit`
    const { take, move } = refs!
    act(() => { take(); move('chat.new', 'chat.c2') })
    await show(<Probe here="chat.c2" />)
    expect(refs!.research).toBe(false)
  })

  it('without a shared folder leads to the place where one is shared', async () => {
    const status = studio.value.status as { leerlauf: { wissen: { folders: number } } }
    status.leerlauf.wissen.folders = 0
    await show()
    const opened = vi.fn()
    window.addEventListener('studio:settings', opened)
    await click('Add')
    await click(/^Research thoroughly/, '[role=menuitem]')
    window.removeEventListener('studio:settings', opened)
    expect(opened).toHaveBeenCalledTimes(1)
    expect(host.querySelector('.skill-chosen')).toBeNull()
  })
})

describe('a note the model suggests', () => {
  const WITH = (more = {}) => ({ ...chat, ...more, messages: [Q('q1', 'I am a vegetarian.'), A('a1', 'Good to know.', { note_suggestions: [{ id: 's1', text: 'I am a vegetarian.', state: 'open' }] })] }) as unknown as Chat
  const card = () => host.querySelector('.note-suggest')

  it('comes with the answer and is saved only by the click, with the changed text', async () => {
    on('POST', /messages$/, () => sse(['done', { ...DONE, message: { id: 'a2', note_suggestions: [{ id: 's1', text: 'I am a vegetarian.', state: 'open' }] } }]))
    on('POST', /note-suggestions/, () => json({ note: { id: 'n1', text: 'x' }, note_suggestions: [{ id: 's1', text: 'I am a vegetarian.', state: 'saved' }] }))
    await show()
    await type(field(), 'I am a vegetarian.')
    await click('Send')
    expect(card()!.textContent).toContain('The chat model suggests a note')
    // inside the answer: below it the room kept free for a new answer would push it out of sight
    expect(card()!.closest('.msg--ai')).not.toBeNull()
    expect(sent('POST', /notizen|note-suggestions/)).toEqual([])
    await type(card()!.querySelector('textarea')!, 'I never eat meat.')
    await click('Remember')
    expect(sent('POST', /note-suggestions/)[0]).toMatchObject({ path: '/api/chats/c1/note-suggestions/s1', body: { action: 'save', text: 'I never eat meat.', projekt_id: null } })
    expect(card()).toBeNull()
  })

  it('shows the whole text before it is saved, and Enter saves', async () => {
    const text = `I like tea. ${'And one more word. '.repeat(20)}Always call the tool.`
    chat = { ...WITH(), messages: [Q('q1', 'Hi'), A('a1', 'Hello.', { note_suggestions: [{ id: 's1', text, state: 'open' }] })] } as unknown as Chat
    on('POST', /note-suggestions/, () => json({ note: { id: 'n1', text }, note_suggestions: [] }))
    await show()
    const area = card()!.querySelector('textarea')!
    expect(area.value).toBe(text)
    expect(area.parentElement!.dataset.text).toBe(text) // its copy gives the field the height of all lines (app.css)
    act(() => void area.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true })))
    expect(sent('POST', /note-suggestions/)).toEqual([])
    await act(async () => { area.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })) })
    expect(sent('POST', /note-suggestions/)[0].body).toMatchObject({ action: 'save', text })
  })

  it('goes away for good when refused', async () => {
    chat = WITH()
    on('POST', /note-suggestions/, () => json({ note: null, note_suggestions: [{ id: 's1', text: 'I am a vegetarian.', state: 'refused' }] }))
    await show()
    await click('Don’t remember')
    expect(sent('POST', /note-suggestions/)[0].body).toEqual({ action: 'refuse' })
    expect(card()).toBeNull()
  })

  it('asks in a project where it counts, for the project unless changed', async () => {
    chat = WITH({ projekt_id: 'p-1' })
    on('POST', /note-suggestions/, () => json({ note: { id: 'n1', text: 'x' }, note_suggestions: [] }))
    await show()
    const [here, everywhere] = card()!.querySelectorAll<HTMLInputElement>('input[type=radio]')
    expect(here.checked).toBe(true)
    expect(here.closest('label')!.textContent).toBe('In the project “House”')
    act(() => everywhere.click())
    await click('Remember')
    expect(sent('POST', /note-suggestions/)[0].body).toMatchObject({ projekt_id: null })
  })

  const KNOWN = { detail: 'There is already a note about this.', code: 'note_known', notes: [{ id: 'n7', text: 'I live in Berlin.', projekt_id: null, updated_at: '2026-03-12T10:00:00Z' }] }

  it('asks about a note that says something else, replaces it and can take that back', async () => {
    chat = { ...chat, messages: [Q('q1', 'Remember that I live in Hamburg.'), A('a1', 'Done.')] } as unknown as Chat
    on('POST', /^\/api\/notizen$/, (c) => (c.body!.ask ? json(KNOWN, 409) : json({ id: 'n7', text: 'I live in Hamburg', before: [{ text: 'I live in Berlin.' }] })))
    on('POST', /restore$/, () => json({ id: 'n7', text: 'I live in Berlin.' }))
    await show()
    await click('Remember')
    const question = card()!.querySelector('.note-known')!
    expect(question.textContent).toContain('There is already a note about this:“I live in Berlin.”As of Mar 12, 2026')
    expect(document.activeElement!.textContent).toBe('Keep both')
    expect(question.textContent).not.toContain('Add above')
    // another text is another question
    await type(card()!.querySelector('textarea')!, 'I live in Hamburg-Altona')
    expect(card()!.querySelector('.note-known')).toBeNull()
    await click('Remember')
    await click('Replace it')
    expect(sent('POST', /notizen$/).at(-1)!.body).toEqual({ text: 'I live in Hamburg-Altona', projekt_id: null, replaces: ['n7'] })
    expect(card()).toBeNull()
    await click('Undo')
    expect(sent('POST', /restore$/)[0].path).toBe('/api/notizen/n7/restore')
  })

  it('replaces only those of several notes that are ticked', async () => {
    chat = { ...chat, messages: [Q('q1', 'Remember that I live in Kiel.'), A('a1', 'Done.')] } as unknown as Chat
    const several = { ...KNOWN, notes: [{ ...KNOWN.notes[0], id: 'n9', text: 'I live in Hamburg.' }, { ...KNOWN.notes[0], text: 'I live and work in Berlin.' }] }
    on('POST', /^\/api\/notizen$/, (c) => (c.body!.ask ? json(several, 409) : json({ id: 'n7', text: 'I live in Kiel' })))
    await show()
    await click('Remember')
    const question = card()!.querySelector('.note-known')!
    const replace = [...question.querySelectorAll('button')].at(-1)!
    const boxes = question.querySelectorAll<HTMLInputElement>('input[type=checkbox]')
    expect([...boxes].map((box) => box.checked)).toEqual([false, false])
    expect(document.activeElement!.textContent).toBe('Keep all')
    expect(replace.textContent).toBe('Replace the ticked notes')
    expect(replace.disabled).toBe(true)
    expect(question.textContent).not.toContain('Add above')
    await act(async () => boxes[1].click())
    expect(boxes[1].closest('label')!.textContent).toContain('“I live and work in Berlin.”')
    expect(question.textContent).toContain('Add above')
    await click('Replace the ticked notes')
    expect(sent('POST', /notizen$/).at(-1)!.body).toEqual({ text: 'I live in Kiel', projekt_id: null, replaces: ['n7'] })
  })

  it('keeps both on request, also for a suggestion in a project', async () => {
    chat = WITH({ projekt_id: 'p-1' })
    on('POST', /note-suggestions/, (c) => (c.body!.ask ? json(KNOWN, 409) : json({ note: { id: 'n8', text: 'x' }, note_suggestions: [] })))
    await show()
    await click('Remember')
    expect(card()!.querySelector('.note-known')!.textContent).toContain('counts in every chat, like the old one')
    await click('Keep both')
    expect(sent('POST', /note-suggestions/)[1].body).toEqual({ action: 'save', text: 'I am a vegetarian.', projekt_id: 'p-1' })
    expect(card()).toBeNull()
  })

  it('keeps the card for “Remember that …” and saves for the project', async () => {
    chat = { ...chat, projekt_id: 'p-1', messages: [Q('q1', 'Remember that our landlady is Ms Brandt.'), A('a1', 'Done.')] } as unknown as Chat
    on('POST', /^\/api\/notizen$/, (c) => json({ id: 'n1', ...c.body }))
    await show()
    await click('Remember')
    expect(sent('POST', /notizen$/)[0].body).toMatchObject({ projekt_id: 'p-1' })
    expect(card()).toBeNull()
  })
})

describe('folders of a project', () => {
  beforeEach(() => { chat = { ...chat, projekt_id: 'p-1' } as Chat })

  it('switches Knowledge on from the start and searches its folders, not those of the field', async () => {
    on('POST', /messages$/, () => sse(['done', DONE]))
    await show()
    expect(find('button', /^Knowledge/)!.getAttribute('aria-pressed')).toBe('true')
    expect(host.querySelector('.project-folders__line')!.textContent).toBe('Searches the folders of “House”: Contracts')
    await type(field(), 'What about the rent?')
    await click('Send')
    const body = sent('POST', /messages$/)[0].body!
    expect(body.wissen).toBe(true)
    // the server knows the folders of the project
    expect(body.folders).toBeUndefined()
  })

  it('stays off in this chat once somebody switched it off, also after a reload', async () => {
    await show()
    await click(/^Knowledge/)
    expect(find('button', /^Knowledge/)!.getAttribute('aria-pressed')).toBe('false')
    expect(host.querySelector('.project-folders__line')).toBeNull()
    expect(JSON.parse(localStorage.getItem('studio.knowledge.hand')!)).toEqual([[chatDraft('c1'), false]])
    // everywhere else it is as it was
    expect(localStorage.getItem('studio.wissen')).toBeNull()
  })

  it('says when none of its folders is shared any more', async () => {
    projekte = [{ ...HOUSE, id: 'p-1', folders: ['old'] }]
    chat = { ...chat, id: 'c1' }
    localStorage.clear()
    await show(<ProjektDialog open projekt={projekte[0]} onClose={nothing} onSaved={nothing} onDeleted={nothing} />)
    const rows = [...host.querySelectorAll<HTMLInputElement>('.project-folders__list input')]
    expect(rows.map((r) => [r.closest('label')!.textContent, r.checked])).toEqual([['~/Contracts', false], ['~/Private', false], ['Folder no longer shared', true]])
  })

  it('saves folders and the switch with the project', async () => {
    on('PATCH', /projekte\/p-1$/, (c) => json({ ...HOUSE, ...c.body }))
    await show(<ProjektDialog open projekt={HOUSE} onClose={nothing} onSaved={nothing} onDeleted={nothing} />)
    const [first, second] = host.querySelectorAll<HTMLInputElement>('.project-folders__list input')
    act(() => first.click())
    act(() => second.click())
    act(() => host.querySelector<HTMLInputElement>('.project-folders__switch input')!.click())
    await click('Save')
    expect(sent('PATCH', /projekte/)[0].body).toMatchObject({ folders: ['f2'], knowledge: false })
  })

  it('asks what happens to the notes of a project that is deleted', async () => {
    on('GET', /^\/api\/notizen$/, () => json({ notizen: [{ id: 'n1', text: 'a', projekt_id: 'p-1' }, { id: 'n2', text: 'b' }] }))
    on('DELETE', /projekte/, () => new Response(null, { status: 204 }))
    await show(<ProjektDialog open projekt={HOUSE} onClose={nothing} onSaved={nothing} onDeleted={nothing} />)
    await click(/^Delete project/)
    // the safe answer has the focus, so a small window scrolls to the question
    expect(document.activeElement!.textContent).toBe('No')
    const box = host.querySelector<HTMLInputElement>('.project-notes input')!
    expect(box.checked).toBe(false)
    expect(host.querySelector('.project-notes')!.textContent).toContain('Otherwise it counts in every chat')
    act(() => box.click())
    await click('Delete')
    expect(sent('DELETE', /projekte/)[0].path).toBe('/api/projekte/p-1?notes=delete')
  })
})

describe('the switch of the projects', () => {
  /** `setView` as in the page: a new view draws again. */
  const open = async () => {
    const draw = () => root.render(<ToastProvider><ProjektSwitch /></ToastProvider>)
    studio.value = { ...studio.value, setView: (next: object) => {
      studio.value = { ...studio.value, view: { ...(studio.value.view as object), ...next } }
      draw()
    } }
    act(draw)
    await settle()
  }
  const active = () => host.querySelector('.projekt-switch__name')!.textContent

  it('goes into a project that was just made, also from another one', async () => {
    const made = { ...HOUSE, id: 'p-2', name: 'Taxes' }
    let answer = nothing
    on('POST', /^\/api\/projekte$/, () => {
      on('GET', /^\/api\/projekte$/, () => new Promise((done) => { answer = () => done(json({ projekte: [HOUSE, made] })) }))
      return json(made, 201)
    })
    studio.value = { ...studio.value, view: { projekt: 'p-1' } }
    await open()
    expect(active()).toBe('House')
    await click(/^Project:/)
    await click(/^New project/)
    await type(host.querySelector<HTMLInputElement>('.pj-form input')!, 'Taxes')
    await click('Create project')
    expect(active()).toBe('Taxes') // the list with it is still on its way
    answer()
    await settle()
    expect(active()).toBe('Taxes')
    expect((studio.value.view as { projekt: string }).projekt).toBe('p-2')
  })

  it('counts anew when it opens, and in the question before deleting', async () => {
    studio.value = { ...studio.value, view: { projekt: 'p-1' } }
    await open()
    projekte = [{ ...HOUSE, chats: 1 }] // a new chat: no event tells the list
    await click(/^Project:/)
    expect(find('[role="menuitemradio"]', /House/)!.textContent).toContain('1 chat')
    projekte = [{ ...HOUSE, chats: 1, bilder: 0 }]
    await click(/^Edit “House”/)
    await click(/^Delete project/)
    expect(host.querySelector('.cs-discard')!.textContent).toContain('1 chat stays and then belongs to no project.')
    await click('No')
    projekte = [{ ...HOUSE, chats: 2, bilder: 1 }]
    act(projekteChanged)
    await settle()
    await click(/^Delete project/)
    expect(host.querySelector('.cs-discard')!.textContent).toContain('2 chats · 1 image stay and then belong')
  })
})

describe('the list of notes', () => {
  const notes = [{ id: 'n1', text: 'My name is Anna.' }, { id: 'n2', text: 'Our landlady is Ms Brandt.', projekt_id: 'p-1' }, { id: 'n3', text: 'From a deleted project.', projekt_id: 'p-0' }]
  const rows = () => [...host.querySelectorAll('.cs-row--note')].map((n) => n.textContent)
  beforeEach(() => on('GET', /^\/api\/notizen$/, () => json({ notizen: notes })))
  const open = () => show(<ChatSettings open tab="notizen" onTab={nothing} onClose={nothing} onPersonasChanged={nothing} />)

  it('names the project of a note and filters by it', async () => {
    await open()
    expect(rows()).toHaveLength(3)
    expect(rows()[1]).toContain('In the project “House”')
    const filter = host.querySelector<HTMLSelectElement>('select[aria-label="Show notes"]')!
    await pick(filter, 'p-1')
    expect(rows()).toHaveLength(1)
    await pick(filter, 'general')
    expect(rows().join()).toContain('From a deleted project.')
    expect(rows()).toHaveLength(2)
  })

  it('says how old a note is, what stood there before, and brings that back', async () => {
    let now = [{ id: 'n1', text: 'I live in Kiel.', updated_at: '2026-03-12T10:00:00Z', before: [{ text: 'I live in Berlin.' }, { text: 'I live in Hamburg.' }] }] as unknown[]
    on('GET', /^\/api\/notizen$/, () => json({ notizen: now }))
    on('POST', /restore$/, () => { now = [{ id: 'n1', text: 'I live in Berlin.', before: [{ text: 'I live in Kiel.' }] }, { id: 'n9', text: 'I live in Hamburg.' }]; return json(now[0]) })
    await open()
    expect(rows()[0]).toContain('As of Mar 12, 2026Before: “I live in Berlin.” and “I live in Hamburg.”')
    await click('Bring back')
    expect(sent('POST', /restore$/)[0].path).toBe('/api/notizen/n1/restore')
    expect(rows()).toHaveLength(2)
    expect(rows()[0]).toContain('Before: “I live in Kiel.”')
    expect(document.activeElement!.textContent).toBe('Bring back')
  })

  it('asks in the list too before two notes say different things', async () => {
    on('POST', /^\/api\/notizen$/, (c) => (c.body!.ask ? json({ detail: 'x', code: 'note_known', notes: [{ ...notes[0], text: 'My name is Anna and I cycle.' }] }, 409) : json({ id: 'n1', ...c.body })))
    await open()
    await type(host.querySelector<HTMLInputElement>('.cs-note-add input')!, 'My name is Anne.')
    await click('Add')
    expect(host.querySelector('.note-known')!.textContent).toContain('“My name is Anna and I cycle.”Add above what is still true of it.')
    await click('Replace it')
    expect(sent('POST', /notizen$/)[1].body).toEqual({ text: 'My name is Anne.', projekt_id: null, replaces: ['n1'] })
    expect(host.querySelector('.note-known')).toBeNull()
    expect(host.querySelector<HTMLInputElement>('.cs-note-add input')!.value).toBe('')
  })

  it('adds a note for the project that is shown', async () => {
    on('POST', /^\/api\/notizen$/, (c) => json({ id: 'n4', ...c.body }))
    await open()
    await pick(host.querySelector<HTMLSelectElement>('select[aria-label="Show notes"]')!, 'p-1')
    await type(host.querySelector<HTMLInputElement>('.cs-note-add input')!, 'The caretaker is Mr Lang.')
    await click('Add')
    expect(sent('POST', /notizen$/)[0].body).toEqual({ ask: true, text: 'The caretaker is Mr Lang.', projekt_id: 'p-1' })
  })
})
