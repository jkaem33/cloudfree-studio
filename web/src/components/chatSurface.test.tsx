// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Chat, Status } from '../api/types'
import { chatAction, setViewMode } from '../lib/chatView'
import { useChats } from '../state/chats'
import { CHAT_EVENT } from '../state/studio'
import { ChatView } from './ChatView'
import { ToastProvider } from './ui'

/* The chat surface in the real chat view, against a small fake server. */

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({
  ...(await original<typeof import('../state/studio')>()),
  useStudio: () => studio.value,
}))

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

interface Call { method: string; path: string; body: Record<string, unknown> | null }
const json = (data: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(data), { status, headers: { 'content-type': 'application/json' } })
let calls: Call[]
let hints: Record<string, unknown>
let chats: Record<string, Chat>
let host: HTMLDivElement
let root: Root
let current: ReturnType<typeof useChats>
let narrow = false
/** What the page watches for its size; jsdom has no layout that could change. */
let resized: (() => void)[]

const M = (id: string, role: string, content: string, more = {}) => ({ id, role, content, ...more })
const chat = (id: string, title: string, messages: unknown[], more = {}) =>
  ({ id, title, updated_at: '2026-12-20T08:00:00Z', messages, ...more }) as unknown as Chat

const nothing = () => {}
const api = () => current
function View({ first }: { first: string }) {
  const [initial] = useState(first)
  const all = useChats(true, initial)
  current = all
  return (
    <ToastProvider>
      <ChatView chats={all} active onOpenDrawer={nothing} drawerOpen={false} showMenuButton={false}
        onUsePrompt={nothing} onNewChat={nothing} composerFocus={0} incoming={null} />
    </ToastProvider>
  )
}
const settle = (ms = 60) => act(async () => { for (let i = 0; i < ms / 5; i++) await new Promise((r) => setTimeout(r, 5)) })
async function open(first = 'c1') {
  act(() => root.render(<View first={first} />))
  await settle()
}
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)
const button = (name: string) => [...document.querySelectorAll<HTMLElement>('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent)?.trim() === name)
async function click(name: string) {
  const b = button(name)
  if (!b) throw new Error(`no button ${name}: ${[...document.querySelectorAll('button')].map((x) => x.getAttribute('aria-label') ?? x.textContent).join(' | ')}`)
  await act(async () => b.click())
  await settle()
}
const item = async (menu: string, name: string) => {
  await click(menu)
  const line = [...document.querySelectorAll<HTMLElement>('[role^=menuitem]')].find((b) => b.querySelector('.menu__label')?.textContent === name)
  if (!line) throw new Error(`no line ${name}: ${[...document.querySelectorAll('.menu__label')].map((x) => x.textContent).join(' | ')}`)
  await act(async () => line.click())
  await settle()
}
async function key(k: string, more: KeyboardEventInit = {}, target: EventTarget = document.activeElement ?? document.body) {
  const e = new KeyboardEvent('keydown', { key: k, code: /^[a-z]$/i.test(k) ? `Key${k.toUpperCase()}` : k, bubbles: true, cancelable: true, ...more })
  await act(async () => { target.dispatchEvent(e) })
  await settle(30)
  return e.defaultPrevented
}
function type(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const field = () => $<HTMLTextAreaElement>('#composer-input')!
const asked = (method: string, path: string) => calls.filter((c) => c.method === method && c.path === path)
const news = (detail: object) => act(async () => { window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail })); await new Promise((r) => setTimeout(r, 30)) })

beforeEach(() => {
  localStorage.clear()
  setViewMode('normal')
  narrow = false
  resized = []
  calls = []
  hints = {}
  chats = {
    c1: chat('c1', 'Lisbon', [
      M('q1', 'user', 'What is worth a visit?'),
      M('a1', 'assistant', 'Alfama and Sintra.', { thinking: 'Sintra is a day trip.', stats: { tokens: 9, tokens_per_second: 40 } }),
      M('q2', 'user', 'How long for Sintra?'),
      M('a2', 'assistant', 'A whole day.', { stats: { tokens: 4, tokens_per_second: 40 } }),
    ]),
    c2: chat('c2', 'Offer', [M('q3', 'user', 'Write an offer.'), M('a3', 'assistant', 'Dear family Berger.')]),
  }
  studio.value = {
    connection: 'live', runPromptHelper: nothing, helper: { target: 'chat', running: false, phase: 'idle', note: null, error: null },
    chatHelper: null, cancelPromptHelper: nothing, dismissHelperResult: nothing, jobs: [], images: [], view: { projekt: null }, setView: nothing, settings: {},
    status: { llm: { state: 'ready' } } as unknown as Status,
  }
  vi.stubGlobal('ResizeObserver', class {
    constructor(private changed: () => void) {}
    observe() { if (!resized.includes(this.changed)) resized.push(this.changed) }
    disconnect() { resized = resized.filter((r) => r !== this.changed) }
    unobserve() {}
  })
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: narrow && query.includes('max-width'), addEventListener() {}, removeEventListener() {} }))
  // jsdom has no layout: the chat is wide enough for two
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 1200 })
  Element.prototype.scrollTo = nothing
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.show ??= function show(this: HTMLDialogElement) { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute('open') }
  vi.spyOn(document, 'hasFocus').mockReturnValue(true)
  vi.stubGlobal('CSS', { escape: (s: string) => s })
  vi.stubGlobal('fetch', async (input: string, init: RequestInit = {}) => {
    const call: Call = { method: (init.method ?? 'GET').toUpperCase(), path: String(input), body: typeof init.body === 'string' ? JSON.parse(init.body) : null }
    calls.push(call)
    const [, id, rest] = /^\/api\/chats\/([^/?]+)\/?(.*)$/.exec(call.path) ?? []
    if (call.path === '/api/chats') return json(Object.values(chats).map(({ messages: _, ...c }) => c))
    if (call.path === '/api/personas') return json({ personas: [] })
    if (call.path === '/api/manners') return json({ manners: [{ id: 'm1', name: 'For my boss', text: 'Be polite.' }] })
    if (call.path.startsWith('/api/projekte')) return json({ projekte: [] })
    if (!id) return json({}, 500)
    if (!rest) return json(chats[id])
    if (rest === 'hints') return json({ follow_ups: [], recap: null, checks: {}, ...(id === 'c1' ? hints : {}) })
    if (rest.endsWith('/check') && call.method === 'POST') return json({ follow_ups: [], recap: null, checks: { a2: { state: 'running' } } }, 202)
    if (rest.endsWith('/bookmark')) return json({ message_id: 'a2', bookmarked_at: call.body?.on ? '2026-12-30T10:00:00Z' : null })
    return json(null, 204)
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  delete (HTMLElement.prototype as { clientWidth?: number }).clientWidth
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('search in the open chat', () => {
  it('opens with the shortcut, counts, goes on with Enter and closes with Escape', async () => {
    await open()
    field().focus()
    expect(await key('f', { ctrlKey: true })).toBe(true)
    const input = $<HTMLInputElement>('.chat-find__input')!
    expect(document.activeElement).toBe(input)
    type(input, 'sintra')
    await settle()
    const count = () => $('.chat-find__count')!.textContent
    expect(count()).toBe('1 of 2')
    await key('Enter')
    expect(count()).toBe('2 of 2')
    await key('Enter')
    expect(count()).toBe('1 of 2')
    await key('Enter', { shiftKey: true })
    expect(count()).toBe('2 of 2')
    // what is folded is counted apart and opened on request
    expect($('.chat-find__closed')!.textContent).toContain('1 more in a closed part')
    await click('Open them')
    await settle(120)
    expect($('.think__text')!.textContent).toBe('Sintra is a day trip.')
    expect(count()).toBe('1 of 3')
    await key('Escape')
    expect($('.chat-find')).toBeNull()
    expect($('.think__text')).toBeNull()
    await settle()
    expect(document.activeElement).toBe(field())
  })
  it('keeps room for its bar above the first question, and gives it back', async () => {
    await open()
    const el = $('.conv-scroll')!
    Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, get: () => 46 })
    try {
      await key('f', { ctrlKey: true })
      expect(el.style.getPropertyValue('--find-h')).toBe('54px')
      await click('Close the search')
      expect(el.style.getPropertyValue('--find-h')).toBe('0px')
    } finally {
      delete (HTMLElement.prototype as { offsetHeight?: number }).offsetHeight
    }
  })

  it('leaves the search of the browser alone in a chat without messages', async () => {
    chats.c1.messages = []
    await open()
    expect(await key('f', { ctrlKey: true })).toBe(false)
  })
})

describe('the place in the chat', () => {
  const layout = (size: { height: number; end: number }) => {
    const el = $('.conv-scroll')!
    Object.defineProperty(el, 'clientHeight', { configurable: true, value: 800 })
    Object.defineProperty(el, 'scrollHeight', { configurable: true, get: () => size.height })
    vi.spyOn(el, 'getBoundingClientRect').mockReturnValue({ top: 0, bottom: 800 } as DOMRect)
    vi.spyOn($('.conv')!.lastElementChild!.lastElementChild!.querySelector('.msg__body')!, 'getBoundingClientRect').mockImplementation(() => ({ bottom: size.end - el.scrollTop }) as DOMRect)
    return el
  }
  const grown = () => act(async () => resized.forEach((r) => r()))
  const next = async () => {
    hints = { follow_ups: ['Which train?'] }
    await news({ id: 'c1', hints: true })
    await settle()
    expect(document.querySelectorAll('.next-questions__item')).toHaveLength(1)
  }

  it('stays while an answer that grew below the screen is being read', async () => {
    await open()
    const size = { height: 800, end: 700 }
    const el = layout(size)
    await grown()
    expect($('.jump')!.className).toBe('jump')
    Object.assign(size, { height: 2000, end: 1900 })
    await grown()
    expect($('.jump')!.className).toContain('is-shown')
    el.scrollTop = 0
    await next()
    expect(el.scrollTop).toBe(0)
  })
  it('stays at the end for who has gone there', async () => {
    await open()
    const size = { height: 2000, end: 1900 }
    const el = layout(size)
    el.scrollTop = 1200
    await act(async () => el.dispatchEvent(new Event('scroll')))
    size.height = 2100
    await next()
    expect(el.scrollTop).toBe(2100)
  })
  it('has no arrow over the free room under the last answer', async () => {
    await open()
    layout({ height: 2000, end: 700 })
    await grown()
    expect($('.jump')!.className).toBe('jump')
  })
})

describe('a message of the person', () => {
  it('is folded when it is long, and shows a quote as one', async () => {
    chats.c1.messages[0].content = `> Alfama and Sintra.\n\n${'My letter. '.repeat(120)}`
    await open()
    const [letter, short] = [...document.querySelectorAll('.msg--user .msg__bubble')]
    expect(letter.querySelector('blockquote')!.textContent).toBe('Alfama and Sintra.')
    expect(letter.className).toContain('is-folded')
    expect(short.className).not.toContain('is-folded')
    await click('Show all')
    expect(letter.className).not.toContain('is-folded')
    expect(button('Show less')!.getAttribute('aria-expanded')).toBe('true')
    await key('g', { ctrlKey: true, shiftKey: true })
    expect($('.chat-outline__text')!.textContent).toMatch(/^My letter/)
  })
})

describe('questions', () => {
  it('lists them and jumps to one', async () => {
    await open()
    await key('g', { ctrlKey: true, shiftKey: true })
    expect([...document.querySelectorAll('.chat-outline__text')].map((e) => e.textContent)).toEqual(['What is worth a visit?', 'How long for Sintra?'])
    await act(async () => document.querySelectorAll<HTMLElement>('.chat-outline__item')[1].click())
    expect($('.chat-outline')).toBeNull()
    expect(document.activeElement?.textContent).toBe('How long for Sintra?')
  })
  it('brings them back with arrow up', async () => {
    await open()
    field().focus()
    await key('ArrowUp')
    expect(field().value).toBe('How long for Sintra?')
  })
})

describe('the view', () => {
  it('goes from answers only to all details, is remembered and has a shortcut', async () => {
    await open()
    const main = () => $('main')!.dataset.view
    await click('Chat actions')
    const line = (name: string) => [...document.querySelectorAll<HTMLElement>('[role^=menuitem]')].find((b) => b.querySelector('.menu__label')?.textContent === name)!
    await act(async () => line('View').click())
    await act(async () => line('Answers only').click())
    await settle()
    expect(main()).toBe('answers')
    expect(localStorage.getItem('studio.chatView.v1')).toBe('answers')
    await key('x', { ctrlKey: true, shiftKey: true })
    await key('x', { ctrlKey: true, shiftKey: true })
    expect(main()).toBe('details')
    expect($('.think__text')).not.toBeNull()
  })
})

describe('beside an answer', () => {
  it('sets a bookmark, which every window hears', async () => {
    await open()
    // the answers that show the sign; without one the menu sets it
    const marked = () => [...document.querySelectorAll('.msg__copy[aria-pressed]')].map((b) => b.closest('[data-msg-id]')!.getAttribute('data-msg-id'))
    const more = async (label: string) => {
      await act(async () => [...document.querySelectorAll<HTMLElement>('.msg__foot [aria-haspopup=menu]')].at(-1)!.click())
      await act(async () => [...document.querySelectorAll<HTMLElement>('.msg__foot [role=menuitem]')].find((b) => b.textContent!.startsWith(label))!.click())
      await settle()
    }
    expect(marked()).toEqual([])
    await more('Bookmark this answer')
    expect(asked('PUT', '/api/chats/c1/messages/a2/bookmark')[0].body).toEqual({ on: true })
    expect(marked()).toEqual(['a2'])
    await news({ id: 'c1', bookmark: { message_id: 'a2', at: null } })
    expect(marked()).toEqual([])
  })

  it('puts a suggested question into the message field and sends nothing', async () => {
    hints = { follow_ups: ['Which train?', 'And on Monday?'] }
    await open()
    await click('Which train?')
    expect(field().value).toBe('Which train?')
    type(field(), 'My own thought')
    await click('And on Monday?')
    expect(field().value).toBe('My own thought\nAnd on Monday?')
    expect(asked('POST', '/api/chats/c1/messages')).toEqual([])
  })

  it('says where the person left off, until it is closed', async () => {
    hints = { recap: { text: 'Two days are planned.', at: null } }
    await open()
    expect(asked('POST', '/api/chats/c1/hints')[0].body).toEqual({ opened: true })
    expect($('.recap-note')!.textContent).toContain('Two days are planned.')
    await act(async () => $('.recap-note button')!.click())
    expect($('.recap-note')).toBeNull()
    expect(asked('DELETE', '/api/chats/c1/recap')).toHaveLength(1)
  })

  it('asks what may be overlooked and marks the note as no part of the chat', async () => {
    await open()
    await act(async () => [...document.querySelectorAll<HTMLElement>('.msg__foot [aria-haspopup=menu]')].at(-1)!.click())
    await act(async () => [...document.querySelectorAll<HTMLElement>('.msg__foot [role=menuitem]')].find((b) => b.textContent!.startsWith('What am I missing?'))!.click())
    await settle()
    expect(asked('POST', '/api/chats/c1/messages/a2/check')).toHaveLength(1)
    expect($('.check-note')!.textContent).toContain('Reads question and answer again')
    hints = { checks: { a2: { state: 'done', text: 'The palace needs a time slot.' } } }
    await news({ id: 'c1', hints: true })
    expect($('.check-note')!.textContent).toContain('The palace needs a time slot.')
    expect($('.check-note')!.textContent).toContain('Not part of the chat')
    // after every longer answer: silent when nothing stands out
    hints = { checks: { a2: { state: 'done', text: '', auto: true } } }
    await news({ id: 'c1', hints: true })
    expect($('.check-note')).toBeNull()
  })
})

describe('a second chat beside the first', () => {
  it('shows it live, changes places and closes with Escape', async () => {
    await open()
    await act(async () => chatAction({ do: 'beside', id: 'c2' }))
    await settle()
    const side = () => $('.cb')
    expect(side()!.textContent).toContain('Dear family Berger.')
    expect($('main')!.dataset.beside).toBeDefined()
    // that chat goes on in another window
    chats.c2 = { ...chats.c2, messages: [...chats.c2.messages, M('q4', 'user', 'Friendlier.'), M('a4', 'assistant', 'Dear Bergers!')] as Chat['messages'] }
    await news({ id: 'c2', generating: false, last_message_id: 'a4' })
    await settle()
    expect(side()!.textContent).toContain('Dear Bergers!')
    await click('Switch sides')
    expect(api().activeId).toBe('c2')
    expect(side()!.textContent).toContain('A whole day.')
    await key('Escape', {}, side()!)
    expect(api().besideId).toBeNull()
  })
  it('shows the pictures of the chat, its own and those the model made', async () => {
    studio.value = { ...studio.value, imageById: new Map([['i1', { id: 'i1', url: '/media/i1.png', thumb_url: '/media/i1.webp' }]]), missingImages: new Set(), ensureImage: nothing } as never
    chats.c2 = chat('c2', 'Bicycle', [
      M('q3', 'user', 'Like this one, but red.', { images: [{ id: 'cb-1', name: 'bike.jpg', width: 4, height: 3 }] }),
      M('a3', 'assistant', '', { auftraege: [{ job_id: 'j1', prompt: 'a red bicycle', state: 'fertig', image_id: 'i1' }] as never }),
    ])
    await open()
    await act(async () => chatAction({ do: 'beside', id: 'c2' }))
    await settle()
    expect($('.cb .auftrag img')?.getAttribute('src')).toBe('/media/i1.webp')
    await click('View bike.jpg larger')
    expect($('.cb dialog[open]')?.textContent).toContain('bike.jpg')
  })
  it('takes the place of the open one when that is deleted', async () => {
    await open()
    await act(async () => chatAction({ do: 'beside', id: 'c2' }))
    await settle()
    await act(async () => api().remove('c1'))
    await settle()
    expect([api().activeId, api().besideId]).toEqual(['c2', null])
    expect($('main')!.dataset.beside).toBeUndefined()
  })
  it('is not offered on a phone', async () => {
    narrow = true
    await open()
    await act(async () => chatAction({ do: 'beside', id: 'c2' }))
    await settle()
    expect(api().besideId).toBeNull()
  })
})

describe('the manner of answering', () => {
  it('is chosen in the style menu and kept with the chat', async () => {
    await open()
    await item('Choose how answers are written: Answer style', 'For my boss')
    expect(asked('PATCH', '/api/chats/c1')[0].body).toEqual({ manner: 'm1' })
    expect(button('Answer style: For my boss')).toBeDefined()
  })
})

describe('archive and unseen answers', () => {
  it('says that an archived chat is archived and brings it back', async () => {
    chats.c1 = { ...chats.c1, archived: true } as Chat
    await open()
    await click('Bring back')
    expect(asked('PUT', '/api/chats/c1/archive')[0].body).toEqual({ archived: false })
    expect(api().activeSummary?.archived).toBe(false)
  })
  it('reports a chat as seen once the window is in front', async () => {
    chats.c1 = { ...chats.c1, unseen: true } as Chat
    vi.mocked(document.hasFocus).mockReturnValue(false)
    await open()
    expect(asked('POST', '/api/chats/c1/seen')).toEqual([])
    vi.mocked(document.hasFocus).mockReturnValue(true)
    await act(async () => { window.dispatchEvent(new Event('focus')) })
    await settle()
    expect(asked('POST', '/api/chats/c1/seen')).toHaveLength(1)
    expect(api().activeSummary?.unseen).toBe(false)
  })
})
