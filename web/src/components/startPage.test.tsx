// @vitest-environment jsdom
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ResearchState } from '../api/sources'
import type { ChatSummary, KnowledgeOverview, Projekt, Settings } from '../api/types'
import type { ConnectionCall } from '../lib/connections'
import { setViewMode } from '../lib/chatView'
import { OPEN_AREA_EVENT } from '../state/area'
import { MODELS_PAGE_EVENT } from '../state/models'
import { ChatTitle } from './ChatTitle'
import { ConnectionCalls } from './ConnectionCalls'
import { KnowledgeSection } from './Knowledge'
import { ModelPill } from './ModelPill'
import { ProjektDialog } from './Projects'
import { ResearchCard } from './ResearchCard'
import { StartPage } from './StartPage'
import { ToastProvider } from './ui'

/* The first page of a chat and what stands around a chat: nothing important hides, nothing rare shouts. */

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<typeof import('../state/studio')>()), useStudio: () => studio.value }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const nothing = () => {}
let host: HTMLDivElement
let root: Root
let answers: Record<string, unknown>
let calls: { method: string; path: string; body: unknown }[]

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 30)) })
const show = async (node: ReactNode) => { act(() => root.render(<ToastProvider>{node}</ToastProvider>)); await settle() }
const texts = (selector: string) => [...host.querySelectorAll(selector)].map((e) => e.textContent)
const button = (words: string) => [...document.querySelectorAll<HTMLElement>('button, [role^=menuitem]')].find((b) => b.textContent?.includes(words))
async function click(words: string) {
  const b = button(words)
  if (!b) throw new Error(`no button ${words}: ${[...document.querySelectorAll('button')].map((e) => e.textContent).join(' | ')}`)
  await act(async () => b.click())
  await settle()
}
const chat = (id: string, title: string, more: Partial<ChatSummary> = {}) => ({ id, title, updated_at: '2026-12-28T08:00:00Z', ...more }) as ChatSummary

beforeEach(() => {
  localStorage.clear()
  setViewMode('normal')
  calls = []
  answers = { '/api/agent': { runs: [] } }
  studio.value = { connection: 'live', status: { llm: { state: 'ready' }, workbench: 'frei' }, unloadLlm: nothing, setView: nothing, view: {} }
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute('open') }
  vi.stubGlobal('fetch', async (input: string, init: RequestInit = {}) => {
    const path = String(input)
    calls.push({ method: init.method ?? 'GET', path, body: typeof init.body === 'string' ? JSON.parse(init.body) : null })
    const hit = answers[path]
    return new Response(JSON.stringify(hit ?? { detail: 'none' }), { status: hit ? 200 : 404, headers: { 'content-type': 'application/json' } })
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

describe('the first page of a new chat', () => {
  const page = (more: Partial<Parameters<typeof StartPage>[0]> = {}) => (
    <StartPage active chats={[]} text="" vision onText={nothing} onImage={nothing} onAttach={nothing} onTalk={nothing} onResearch={nothing} researchMissing={false} onChat={nothing} {...more} />
  )

  it('names what Studio can do and leads there', async () => {
    const onImage = vi.fn(), onResearch = vi.fn()
    const areas: unknown[] = []
    const heard = (e: Event) => areas.push((e as CustomEvent).detail)
    window.addEventListener(OPEN_AREA_EVENT, heard)
    await show(page({ onImage, onResearch }))
    expect(texts('.start__name')).toEqual(['Make a picture', 'Make a video', 'Ask about a document', 'Talk', 'Learn', 'Task in a folder'])
    await click('Make a picture')
    expect(onImage).toHaveBeenCalledOnce()
    await click('Learn')
    await click('More possibilities')
    await click('Research thoroughly')
    expect(onResearch).toHaveBeenCalledOnce()
    await click('More possibilities')
    await click('See all tools')
    expect(areas).toEqual(['learnTab', 'overview'])
    window.removeEventListener(OPEN_AREA_EVENT, heard)
  })

  it('has something to try for a person without chats, and puts it into the message field', async () => {
    const onText = vi.fn()
    await show(page({ onText }))
    expect(texts('.start__list h3')).toEqual(['Try it out'])
    act(() => host.querySelector<HTMLElement>('.start__row')!.click())
    expect(onText.mock.calls[0][0].length).toBeGreaterThan(10)
  })

  it('goes on where something waits: folder work first, then unread answers, never archived or temporary chats', async () => {
    const onChat = vi.fn()
    answers['/api/agent'] = { runs: [{ id: 'r1', goal: 'Sort the invoices', status: 'plan', active: false, open: 0 }, { id: 'r2', goal: 'Old', status: 'done', active: false, open: 0 }] }
    await show(page({ onChat, chats: [
      chat('a', 'Newest', { updated_at: '2026-12-29T08:00:00Z' }), chat('b', 'Answered', { unseen: true }),
      chat('c', 'Stored', { archived: true, updated_at: '2026-12-30T08:00:00Z' }), chat('d', 'Secret', { temporary: true, updated_at: '2026-12-30T08:00:00Z' }), chat('e', 'Older', { updated_at: '2026-12-01T08:00:00Z' }),
    ] }))
    expect(texts('.start__title')).toEqual(['Sort the invoices', 'Answered', 'Newest'])
    await click('Answered')
    expect(onChat).toHaveBeenCalledWith('b')
  })
})

describe('the title of a chat', () => {
  it('is changed where it stands; Escape keeps the old one', async () => {
    const onRename = vi.fn(async () => {})
    await show(<ChatTitle title="Lisbon" onRename={onRename} />)
    const write = async (value: string, key: string) => {
      await click('Lisbon')
      const field = host.querySelector('input')!
      act(() => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, value)
        field.dispatchEvent(new Event('input', { bubbles: true }))
      })
      act(() => void field.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true })))
      await settle()
    }
    await write('Porto', 'Escape')
    expect(onRename).not.toHaveBeenCalled()
    await write('Porto', 'Enter')
    expect(onRename).toHaveBeenCalledExactlyOnceWith('Porto')
    expect(document.activeElement?.className).toContain('pane-head__rename')
  })
})

describe('"All details"', () => {
  const research: ResearchState = { state: 'done', rounds: 1, found: 3, files: 1, notes: '', open: [], seconds: 42, questions: [{ text: 'When does it start?', found: 3, round: 1 }] }
  const call: ConnectionCall = { id: 'k', server_name: 'Calendar', tool: 'list_events', title: 'Look at events', arguments: { day: 'Monday' }, state: 'done', result: 'Two events', seconds: 1.2 }

  it('opens the research and what connected programs did, "Normal" keeps them in one line', async () => {
    await show(<><ResearchCard research={research} live={false} passages={[]} onSource={nothing} /><ConnectionCalls calls={[call]} /></>)
    expect(host.querySelector('.research__toggle')!.getAttribute('aria-expanded')).toBe('false')
    expect(host.querySelector('.research__toggle')!.textContent).toContain('· 42 s')
    expect(host.querySelector<HTMLDetailsElement>('details.call')!.open).toBe(false)
    act(() => setViewMode('details'))
    expect(host.querySelector('.research__toggle')!.getAttribute('aria-expanded')).toBe('true')
    expect(host.textContent).toContain('When does it start?')
    expect(host.querySelector<HTMLDetailsElement>('details.call')!.open).toBe(true)
  })

  it('a finished call says in words what was done, and opened also the name the program uses', async () => {
    await show(<ConnectionCalls calls={[call]} />)
    const summary = host.querySelector('details.call > summary')!.textContent!
    expect(summary).toContain('Calendar · Look at events')
    expect(summary).not.toContain('list_events')
    expect(host.querySelector('details.call')!.textContent).toContain('list_events')
  })
})

describe('the model button', () => {
  it('changes the chat model with one click', async () => {
    const model = (id: string, name: string) => ({ id, name, role: 'chat', state: 'installed', install: 'complete' })
    answers['/api/models'] = { models: [model('q', 'Qwen3.6 35B'), model('g', 'Gemma 3 12B'), { ...model('n', 'Not here'), state: 'not_installed' }], active: { chat: 'q' } }
    answers['/api/models/active'] = { active: { chat: 'g' }, model: model('g', 'Gemma 3 12B') }
    studio.value.status = { llm: { state: 'ready', model: 'Qwen3.6 35B' }, workbench: 'frei', models: { active_chat: 'q', downloads: [], needs_setup: false } }
    await show(<ModelPill stream={null} />)
    act(() => host.querySelector<HTMLElement>('.pill')!.click())
    await settle()
    expect(texts('.pill-models__name')).toEqual(['Qwen3.6 35B', 'Gemma 3 12B'])
    expect(host.querySelector('.pill-models__item.is-on')!.textContent).toContain('Qwen3.6 35B')
    await click('Gemma 3 12B')
    expect(calls.find((c) => c.path === '/api/models/active')?.body).toEqual({ role: 'chat', id: 'g' })
  })
})

describe('a project', () => {
  const dialog = (projekt: Projekt | null) => <ProjektDialog open projekt={projekt} onClose={nothing} onSaved={nothing} onDeleted={nothing} />
  const more = () => host.querySelector<HTMLDetailsElement>('.pj-more')!

  it('asks for a name and what it is about; picture style and folders wait behind one line, open once set', async () => {
    await show(dialog(null))
    expect(more().open).toBe(false)
    expect(more().querySelector('summary')!.textContent).toBe('Image style and folders')
    act(() => root.render(<ToastProvider><span /></ToastProvider>))
    await show(dialog({ id: 'p', name: 'Wedding', kontext: '', stil: 'watercolor', chats: 0, bilder: 0 } as unknown as Projekt))
    expect(more().open).toBe(true)
  })
})

describe('Settings › Knowledge', () => {
  it('starts with the folders; a missing model has one button, and no switch claims to be on', async () => {
    const asked = vi.fn()
    window.addEventListener(MODELS_PAGE_EVENT, asked)
    answers['/api/wissen'] = { ordner: [], fehler: [], schnellwahl: [], status: {} } as unknown as KnowledgeOverview
    const missing = { available: false, enabled: true, state: 'fehlt', reason: null, current: null, model: null, files: 0, chunks: 0, errors: 0, folders: 0, pending: null, described: 0, total: 0 }
    studio.value.status = { platform: { os: 'macos' }, leerlauf: { beschreiben: missing, wissen: missing } }
    await show(<KnowledgeSection settings={{ bilder_beschreiben: true, wissen_indizieren: true } as Settings} save={async () => true} row={() => ({ busy: false, saved: false, error: null })} />)
    expect(texts('.set-row__label')).toEqual(['Shared folders', 'Read folders', 'Describe images'])
    expect([...host.querySelectorAll('[role=switch]')].map((e) => e.getAttribute('aria-checked') ?? String((e as HTMLInputElement).checked))).toEqual(['false', 'false'])
    expect(host.textContent).not.toMatch(/Qwen|Embedding/)
    await click('Choose a model')
    expect(asked).toHaveBeenCalledOnce()
    window.removeEventListener(MODELS_PAGE_EVENT, asked)
  })
})
