// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Bookmark, Manner } from '../api/chatView'
import type { ChatSummary, Status } from '../api/types'
import { chatAction, setViewMode } from '../lib/chatView'
import { chatDraft, draftOf, setDraft } from '../lib/drafts'
import { questionList, rememberQuestions } from '../lib/inputHistory'
import { saveNotifyPrefs } from '../lib/notify'
import { useChatNotice } from '../state/chatNotice'
import { useChats } from '../state/chats'
import { QUEUE_KEY, enqueue, heldIn, queued } from '../state/queue'
import { CHAT_EVENT } from '../state/studio'
import { BookmarksDialog } from './BookmarksDialog'
import { chatCommands } from './chatCommands'
import { MannersPanel } from './Manners'
import { Sidebar } from './Sidebar'
import { ToastProvider } from './ui'

/* What surrounds the open chat: archive and dots in the sidebar, bookmarks, own manners, notifications. */

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({
  ...(await original<typeof import('../state/studio')>()),
  useStudio: () => studio.value,
}))

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const nothing = () => {}
const json = (data: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(data), { status, headers: { 'content-type': 'application/json' } })
let calls: { method: string; path: string; body: Record<string, unknown> | null }[]
let list: (Partial<ChatSummary> & { id: string })[]
let bookmarks: Bookmark[]
let manners: Manner[]
let host: HTMLDivElement
let root: Root

const settle = (ms = 60) => act(async () => { for (let i = 0; i < ms / 5; i++) await new Promise((r) => setTimeout(r, 5)) })
const show = async (node: React.ReactNode) => {
  act(() => root.render(<ToastProvider>{node}</ToastProvider>))
  await settle()
}
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)
const texts = (selector: string) => [...document.querySelectorAll(selector)].map((e) => e.textContent)
const named = (name: string) => [...document.querySelectorAll<HTMLElement>('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent)?.trim() === name)
async function click(name: string) {
  const b = named(name)
  if (!b) throw new Error(`no button ${name}: ${texts('button').join(' | ')}`)
  await act(async () => b.click())
  await settle()
}
function type(el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }))
  })
}
const news = (detail: object) => act(async () => { window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail })); await new Promise((r) => setTimeout(r, 20)) })
const asked = (method: string, path: string) => calls.filter((c) => c.method === method && c.path === path).map((c) => c.body)

beforeEach(() => {
  localStorage.clear()
  setViewMode('normal')
  calls = []
  list = [
    { id: 'c1', title: 'Lisbon', updated_at: '2026-12-29T08:00:00Z' },
    { id: 'c2', title: 'Offer', updated_at: '2026-12-28T08:00:00Z', unseen: true },
    { id: 'c3', title: 'Old recipe', updated_at: '2026-01-05T08:00:00Z', archived: true },
  ]
  bookmarks = [
    { chat_id: 'c1', title: 'Lisbon', archived: false, temporary: false, message_id: 'a1', question: 'How long for Sintra?', preview: 'A whole day.', bookmarked_at: '2026-12-29T08:00:00Z' },
    { chat_id: 'c3', title: 'Old recipe', archived: true, temporary: false, message_id: 'a9', question: 'How much flour?', preview: '500 g.', bookmarked_at: '2026-01-05T08:00:00Z' },
  ]
  manners = [{ id: 'm1', name: 'For my boss', text: 'Be polite.' }]
  studio.value = {
    connection: 'live', jobs: [], images: [], view: { projekt: null }, setView: nothing, settings: {},
    status: { llm: { state: 'ready' } } as unknown as Status,
  }
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute('open') }
  vi.stubGlobal('fetch', async (input: string, init: RequestInit = {}) => {
    const path = String(input)
    const method = (init.method ?? 'GET').toUpperCase()
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : null
    calls.push({ method, path, body })
    if (path === '/api/chats') return json(list)
    if (path.startsWith('/api/projekte')) return json({ projekte: [] })
    if (path === '/api/bookmarks') return json({ bookmarks })
    if (path.endsWith('/bookmark')) return json({ message_id: 'a1', bookmarked_at: body.on ? '2026-12-30T10:00:00Z' : null })
    if (path === '/api/chats/archive/older') {
      const ids = body.days >= 365 ? [] : ['c1', 'c2']
      if (!body.dry_run) list = list.map((c) => (ids.includes(c.id) ? { ...c, archived: true } : c))
      return json({ ids, count: ids.length })
    }
    if (path === '/api/chats/archive/many') {
      list = list.map((c) => (body.ids.includes(c.id) ? { ...c, archived: body.archived } : c))
      return json(null, 204)
    }
    if (path === '/api/manners' && method === 'POST') {
      manners = [...manners, { id: 'm2', ...body }]
      return json(manners.at(-1), 201)
    }
    if (path === '/api/manners') return json({ manners })
    if (path.startsWith('/api/manners/') && method === 'DELETE') {
      manners = manners.filter((m) => !path.endsWith(m.id))
      return json(null, 204)
    }
    if (path.endsWith('/archive')) return json(null, 204)
    if (path === '/api/chats/c2' && method === 'DELETE') {
      list = list.filter((c) => c.id !== 'c2')
      return json(null, 204)
    }
    if (path === '/api/chats/papierkorb') return json({ chats: [{ key: 'k2', id: 'c2', title: 'Offer', deleted_at: null }] })
    if (path === '/api/chats/papierkorb/k2/wiederherstellen') {
      list = [...list, { id: 'c2', title: 'Offer', updated_at: '2026-12-28T08:00:00Z' }]
      return json({ id: 'c2', title: 'Offer', messages: [] })
    }
    return json({}, 404)
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function Shelf() {
  const chats = useChats(true, null)
  const props = { chats, mode: 'chat', drawer: false, showSwitch: false, settingsOpen: false, onMode: nothing, onClose: nothing, onNewChat: nothing, onSelectChat: nothing }
  return <Sidebar {...(props as unknown as React.ComponentProps<typeof Sidebar>)} />
}
const titles = () => texts('.chat-item__title')
const menuLine = async (title: string, line: string) => {
  const row = [...document.querySelectorAll<HTMLElement>('.chat-item')].find((r) => r.textContent?.includes(title))!
  await act(async () => row.querySelector<HTMLElement>('button[aria-haspopup="menu"]')!.click())
  const item = [...document.querySelectorAll<HTMLElement>('[role=menuitem]')].find((i) => i.textContent?.trim() === line)
  if (!item) throw new Error(`no line ${line}: ${texts('[role=menuitem]').join(' | ')}`)
  await act(async () => item.click())
  await settle()
}

describe('the chat list', () => {
  it('marks a chat with an answer nobody has seen, in words too', async () => {
    await show(<Shelf />)
    const rows = () => texts('a.chat-item__link, .chat-item a')
    expect(rows()).toContain('Offer, New answer')
    expect(rows()).toContain('Lisbon')
    await news({ id: 'c2', unseen: false })
    expect(rows()).toContain('Offer')
    await news({ id: 'c1', unseen: true, run: 'r1', failed: false })
    expect(rows()).toContain('Lisbon, New answer')
  })

  it('keeps archived chats at the end, closed until somebody looks', async () => {
    await show(<Shelf />)
    expect(titles()).toEqual(['Lisbon', 'Offer'])
    const head = named('Archived (1)')!
    expect(head.getAttribute('aria-expanded')).toBe('false')
    await click('Archived (1)')
    expect(titles()).toEqual(['Lisbon', 'Offer', 'Old recipe'])
    await menuLine('Old recipe', 'Bring back from the archive')
    expect(asked('PUT', '/api/chats/c3/archive')).toEqual([{ archived: false }])
    expect(named('Archived')).toBeTruthy()
    expect(document.body.textContent).toContain('Nothing here yet.')
  })

  it('archives a chat and takes it back with Undo', async () => {
    await show(<Shelf />)
    await menuLine('Lisbon', 'Archive')
    expect(titles()).toEqual(['Offer'])
    await click('Undo')
    expect(titles()).toEqual(['Lisbon', 'Offer'])
    expect(asked('PUT', '/api/chats/c1/archive')).toEqual([{ archived: true }, { archived: false }])
  })

  it('keeps the places for now and then in one menu, and the archive opened from there stands first', async () => {
    await show(<Shelf />)
    const pick = async (line: string) => {
      await click('More about your chats')
      const item = [...document.querySelectorAll<HTMLElement>('[role=menuitem]')].find((i) => i.textContent?.startsWith(line))!
      await act(async () => item.click())
      await settle(300) // the menu leaves first
    }
    await click('More about your chats')
    expect(texts('[role=menuitem]').map((l) => l!.replace(/from .*/, ''))).toEqual(['Bookmarks', 'Archived (1)', 'Deleted chats', 'Bring in chats'])
    await click('More about your chats')
    await pick('Archived')
    expect(titles()).toEqual(['Old recipe', 'Lisbon', 'Offer'])
    await click('Archived (1)')
    expect(titles()).toEqual(['Lisbon', 'Offer'])
    await pick('Deleted chats')
    expect($('dialog[open]')!.textContent).toContain('Deleted chats')
  })

  it('gives the focus to the neighbour of a deleted chat, once the question no longer covers the list', async () => {
    await show(<Shelf />)
    const focused: string[] = []
    const watch = () => focused.push(`${document.activeElement?.closest('.chat-item')?.querySelector('.chat-item__title')?.textContent} ${!$('dialog[open]')}`)
    await menuLine('Offer', 'Delete …')
    // the browser may draw before React has closed the question
    vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) => { run(0); return 0 })
    document.addEventListener('focusin', watch)
    await act(async () => [...$('dialog[open]')!.querySelectorAll('button')].find((b) => b.textContent === 'Delete')!.click())
    await settle()
    document.removeEventListener('focusin', watch)
    expect(focused).toEqual(['Lisbon true'])
  })

  it('deletes after a question, forgets what waited there, and brings all of it back with Undo', async () => {
    enqueue('c1', 'stays', {})
    enqueue('c2', 'goes', {})
    setDraft(chatDraft('c2'), 'half a sen')
    rememberQuestions('c2', ['What did we offer?'])
    await show(<Shelf />)
    await menuLine('Offer', 'Delete …')
    const yes = [...$('dialog[open]')!.querySelectorAll('button')].find((b) => b.textContent === 'Delete')!
    await act(async () => yes.click())
    await settle()
    expect(titles()).toEqual(['Lisbon'])
    expect(Object.keys(JSON.parse(localStorage.getItem(QUEUE_KEY)!))).toEqual(['c1'])
    expect(draftOf(chatDraft('c2'))).toBe('')
    expect(questionList(null, [])).toEqual([])
    await click('Undo')
    expect(asked('POST', '/api/chats/papierkorb/k2/wiederherstellen')).toHaveLength(1)
    expect(titles()).toEqual(['Lisbon', 'Offer'])
    // with what was not sent; it does not go out by itself
    expect(draftOf(chatDraft('c2'))).toBe('half a sen')
    expect(queued('c2').map((q) => q.text)).toEqual(['goes'])
    expect(heldIn('c2')).toEqual({ why: 'stopped' })
  })

  it('says how many old chats it would archive before it does, and can undo all of them', async () => {
    await show(<Shelf />)
    await click('Archived (1)')
    await click('Archive older chats …')
    const dialog = $('dialog[open]')!
    expect(dialog.textContent).toContain('2 chats go into the archive.')
    expect(asked('POST', '/api/chats/archive/older')).toEqual([{ days: 90, dry_run: true }])
    type(dialog.querySelector('select')!, '365')
    await settle()
    expect(dialog.textContent).toContain('No chat is that old.')
    const go = [...dialog.querySelectorAll('button')].find((b) => b.textContent === 'Archive')!
    expect(go.disabled).toBe(true)
    type(dialog.querySelector('select')!, '180')
    await settle()
    await act(async () => go.click())
    await settle()
    expect(asked('POST', '/api/chats/archive/older').at(-1)).toEqual({ days: 180, dry_run: false })
    expect($('dialog[open]')).toBeNull()
    expect(document.body.textContent).toContain('All chats are in the archive.')
    await click('Undo')
    expect(asked('POST', '/api/chats/archive/many')).toEqual([{ ids: ['c1', 'c2'], archived: false }])
    expect(titles().slice(0, 2)).toEqual(['Lisbon', 'Offer'])
  })
})

describe('bookmarks', () => {
  const openList = async (onOpenChat = vi.fn()) => {
    await show(<BookmarksDialog onOpenChat={onOpenChat} />)
    expect($('dialog')).toBeNull()
    act(() => chatAction({ do: 'bookmarks' }))
    await settle()
    return onOpenChat
  }

  it('list the answers and open the chat at that place', async () => {
    const onOpenChat = await openList()
    expect(texts('.bm-open')).toEqual(['How long for Sintra?', 'How much flour?'])
    expect($('dialog')!.textContent).toContain('archived')
    await click('How long for Sintra?')
    expect(onOpenChat).toHaveBeenCalledWith('c1')
    expect($('dialog')).toBeNull()
  })

  it('close before they leave the page, so that the focus finds its way back', async () => {
    const attached: boolean[] = []
    const close = vi.spyOn(HTMLDialogElement.prototype, 'close').mockImplementation(function (this: HTMLDialogElement) { attached.push(this.isConnected) })
    await openList()
    await click('How long for Sintra?')
    close.mockRestore()
    expect(attached).toEqual([true])
  })

  it('can be taken off the list and put back', async () => {
    await openList()
    await click('Remove the bookmark in “Lisbon”')
    expect(asked('PUT', '/api/chats/c1/messages/a1/bookmark')).toEqual([{ on: false }])
    await click('Undo')
    expect(asked('PUT', '/api/chats/c1/messages/a1/bookmark').at(-1)).toEqual({ on: true })
  })

  it('say how to make the first one', async () => {
    bookmarks = []
    await openList()
    expect($('dialog')!.textContent).toContain('No bookmarks yet.')
  })
})

describe('own manners', () => {
  it('are added with a name and an instruction, and say what is missing', async () => {
    const onDirty = vi.fn()
    await show(<MannersPanel onDirty={onDirty} />)
    expect(texts('.cs-row__name')).toEqual(['For my boss'])
    await click('New style')
    const name = $<HTMLInputElement>('.cs-form input')!
    expect(document.activeElement).toBe(name)
    type(name, 'Pirate')
    expect(onDirty).toHaveBeenLastCalledWith(true)
    act(() => $<HTMLFormElement>('.cs-form')!.requestSubmit())
    const text = $<HTMLTextAreaElement>('.cs-form textarea')!
    expect(document.activeElement).toBe(text)
    expect($('.cs-field__error')!.textContent).toBe('Say how to answer.')
    expect(asked('POST', '/api/manners')).toEqual([])
    type(text, 'Answer like a pirate.')
    act(() => $<HTMLFormElement>('.cs-form')!.requestSubmit())
    await settle()
    expect(asked('POST', '/api/manners')).toEqual([{ name: 'Pirate', text: 'Answer like a pirate.' }])
    expect(texts('.cs-row__name')).toEqual(['For my boss', 'Pirate'])
    expect(onDirty).toHaveBeenLastCalledWith(false)
  })

  it('stop at twenty', async () => {
    manners = Array.from({ length: 20 }, (_, i) => ({ id: `m${i}`, name: `Manner ${i}`, text: 'x' }))
    await show(<MannersPanel onDirty={nothing} />)
    expect(named('New style')).toBeUndefined()
    expect(document.body.textContent).toContain('That is the limit: 20 styles.')
  })
})

describe('the notification for a finished answer', () => {
  let shown: { title: string; body?: string; tag?: string; onclick?: () => void }[]
  let front: boolean
  const open = vi.fn()
  function Notice({ visible }: { visible: string }) {
    useChatNotice((id) => id === visible, open)
    return null
  }
  beforeEach(() => {
    shown = []
    front = true
    open.mockClear()
    vi.stubGlobal('Notification', class {
      static permission = 'granted'
      onclick?: () => void
      constructor(public title: string, options: { body?: string; tag?: string }) { shown.push(Object.assign(this, options)) }
      close() {}
    })
    vi.spyOn(document, 'hasFocus').mockImplementation(() => front)
    vi.spyOn(window, 'focus').mockImplementation(nothing)
    vi.useFakeTimers()
  })
  afterEach(() => vi.useRealTimers())
  const say = (detail: object) => act(() => {
    window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail }))
    vi.advanceTimersByTime(1000)
  })
  const render = (on: boolean) => {
    saveNotifyPrefs({ fertig: false, titel: true, chat: on })
    act(() => root.render(<Notice visible="c1" />))
  }

  it('comes for a chat that is not on the screen, names nothing and opens it', () => {
    render(true)
    say({ id: 'c2', unseen: true, title: 'Secret plans', failed: false })
    expect(shown.map(({ title, body }) => ({ title, body }))).toEqual([{ title: 'The answer is ready', body: 'Click to open the chat.' }])
    shown[0].onclick!()
    expect(open).toHaveBeenCalledWith('c2')
  })

  it('stays away for the chat in front, and comes for it when Studio is behind another app', () => {
    render(true)
    say({ id: 'c1', unseen: true })
    expect(shown).toEqual([])
    front = false
    say({ id: 'c1', unseen: true, failed: true })
    expect(shown.map((n) => n.title)).toEqual(['The answer broke off'])
  })

  it('is called off when another window shows the chat, and needs its own switch', () => {
    render(true)
    act(() => void window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail: { id: 'c2', unseen: true } })))
    say({ id: 'c2', unseen: false })
    expect(shown).toEqual([])
    render(false)
    say({ id: 'c2', unseen: true })
    expect(shown).toEqual([])
  })
})

describe('the command palette', () => {
  const ids = (opts: { chat: boolean; phone: boolean }) => chatCommands(opts).map((c) => c.id)
  it('offers what the open chat can do, and only the bookmarks elsewhere', () => {
    expect(ids({ chat: true, phone: false })).toEqual(['lesezeichen'])
    const main = document.createElement('main')
    main.className = 'chat'
    document.body.appendChild(main)
    expect(ids({ chat: true, phone: false })).toEqual(['im-chat-suchen', 'fragen', 'chat-daneben', 'lesezeichen', 'ansicht-answers', 'ansicht-normal', 'ansicht-details'])
    expect(ids({ chat: false, phone: true })).toEqual(['lesezeichen', 'ansicht-answers', 'ansicht-normal', 'ansicht-details'])
    main.remove()
  })
})
