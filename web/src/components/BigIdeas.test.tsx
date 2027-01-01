// @vitest-environment jsdom
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ChatAuftrag, Figur, Job, Storyboard, StoryboardShot, StoryboardSummary, StudioImage } from '../api/types'
import { api } from '../api/client'
import { MODELS_PAGE_EVENT } from '../state/models'
import { ChatAuftraege, StoryboardNav, StoryboardPage } from './BigIdeas'
import { ToastProvider } from './ui'

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<typeof import('../state/studio')>()), useStudio: () => studio.value }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
const no = () => {}
const button = (text: string) => [...host.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent ?? '').includes(text))
const press = (text: string) => act(async () => button(text)!.click())
const show = (node: ReactNode) => act(async () => root.render(<ToastProvider>{node}</ToastProvider>))
const images = (over = {}) => ({ features: { images: { available: true, supported: true, ...over } }, estimates: { entwurf: 540 }, llm: { state: 'unloaded', model: 'x' } })
const set = (over: Record<string, unknown> = {}) => {
  studio.value = { status: images(), jobs: [], imageById: new Map(), missingImages: new Set(), ensureImage: no, subscribeJobTransitions: () => no, connection: 'online', ...over }
}
const job = (over: Partial<Job>) => ({ at: Date.now(), job: { sheet: 'B-0001', prompt: 'a fox', width: 1216, height: 896, preset: 'entwurf', created_at: '2026-12-16T12:00:00Z', ...over } as Job })
const image = (id: string) => ({ id, url: `/media/${id}.png`, width: 1344, height: 768, created_at: '2026-12-16T12:00:00Z' }) as StudioImage

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  HTMLElement.prototype.showPopover = no
  HTMLElement.prototype.hidePopover = no
  set()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

/* ---------- a picture asked for in the chat ---------- */

const card = (over: Partial<ChatAuftrag>) => <ChatAuftraege chatId="c" messageId="m" auftraege={[{ job_id: 'one', sheet: 'B-0001', prompt: 'a fox', format: 'quer', state: 'wartet', ...over }]} />

it('a card without an image model says so and leads to one; then the picture can be ordered', async () => {
  set({ status: images({ available: false, reason: 'model_missing' }) })
  const opened = vi.fn()
  window.addEventListener(MODELS_PAGE_EVENT, opened)
  const waits = () => card({ job_id: null, state: 'vorschlag', grund: 'modell' })
  await show(waits())
  expect(host.textContent).toContain('This still needs an image model.')
  expect(button('Order image')).toBeUndefined()
  await press('Choose an image model')
  expect(opened).toHaveBeenCalled()
  window.removeEventListener(MODELS_PAGE_EVENT, opened)
  set()
  await show(waits())
  expect(button('Order image')).toBeDefined()
  expect(host.textContent).not.toMatch(/still needs|did not write/)
})

it('a card of a paused queue gives the whole reason and goes on with one click', async () => {
  const setQueuePaused = vi.fn(async () => {})
  set({ jobs: [job({ id: 'one', state: 'wartet', hold: 'You paused the queue.', hold_kind: 'nutzer', expected_seconds: 45 })], setQueuePaused })
  await show(card({}))
  expect(host.textContent).toContain('You paused the queue.')
  expect(host.textContent).not.toContain('45 s')
  await press('Resume')
  expect(setQueuePaused).toHaveBeenCalledWith(false)
})

it('a failed card shows the picture that was made again, here or in the gallery', async () => {
  const again = { job_id: 'two', sheet: 'B-0002', prompt: 'a fox', format: 'quer', state: 'wartet' } as ChatAuftrag
  const decide = vi.spyOn(api, 'decideChatAuftrag').mockResolvedValue({ auftrag: again })
  await show(card({ state: 'fehler', error: 'no memory' }))
  await press('Try again')
  expect(decide).toHaveBeenCalledWith('c', { message_id: 'm', index: 0, aktion: 'erneut' })
  expect(host.textContent).toContain('B-0002')
  expect(host.textContent).not.toContain('no memory')
  act(() => root.unmount())
  root = createRoot(host)
  set({ jobs: [job({ id: 'one', state: 'fehler', error: 'no memory' }), job({ id: 'three', sheet: 'B-0003', state: 'druckt', retry_of: 'one' })] })
  await show(card({ state: 'fehler', error: 'no memory' }))
  expect(host.textContent).toContain('B-0003')
  expect(host.textContent).not.toContain('no memory')
})

it('"Cancel" on a card can be undone, and the focus stays on the card when its buttons change', async () => {
  const waits = [job({ id: 'one', state: 'wartet' })]
  const cancelled = [job({ id: 'one', state: 'abgebrochen' })]
  const restoreJobs = vi.fn(async () => {})
  const cancelJob = vi.fn(async () => { set({ jobs: cancelled, restoreJobs }); await show(card({})); return cancelled[0].job })
  set({ jobs: waits, cancelJob, restoreJobs })
  await show(card({}))
  button('Cancel')!.focus()
  await press('Cancel')
  expect(cancelJob).toHaveBeenCalledWith('one')
  await vi.waitFor(() => expect(document.activeElement).toBe(host.querySelector('.auftrag')))
  await press('Undo')
  expect(restoreJobs).toHaveBeenCalledWith(['one'])
  // a run of minutes asks first, as in the queue
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  set({ jobs: [job({ id: 'one', state: 'druckt', expected_seconds: 300 })], cancelJob, restoreJobs })
  await show(card({}))
  await press('Cancel')
  expect(cancelJob).toHaveBeenCalledTimes(1)
  expect(document.querySelector('dialog[open]')!.textContent).toContain('Cancel B-0001?')
})

/* ---------- storyboards ---------- */

it('the sidebar shows the newest storyboards, the open one and all of them on a click', async () => {
  vi.spyOn(api, 'storyboards').mockResolvedValue(Array.from({ length: 15 }, (_, i) => ({ id: `b${i}`, titel: `Book ${i}`, shots: 2, fertig: 0 }) as StoryboardSummary))
  await show(<StoryboardNav activeId="b14" open onOpen={no} />)
  const books = () => [...host.querySelectorAll('.sb-nav__title')].map((e) => e.textContent)
  expect(books()).toEqual([...Array.from({ length: 12 }, (_, i) => `Book ${i}`), 'Book 14'])
  await press('Show all 15')
  expect(books()).toHaveLength(15)
  await press('Show less')
  expect(books()).toHaveLength(13)
})

const shot = (id: string, over: Partial<StoryboardShot> = {}) => ({ id, nummer: Number(id), titel: `Scene ${id}`, beschreibung: `Words ${id}`, prompt: 'a fox', job_id: null, image_id: null, sheet: null, state: null, error: null, image: null, ...over }) as StoryboardShot
const board = (shots: StoryboardShot[]) => ({ id: 's', titel: 'The fox', geschichte: 'x', state: 'bereit', planning: false, width: 1344, height: 768, format: 'breit', stil: '', seed: 1, anzahl: shots.length, shots }) as unknown as Storyboard
const page = async (shots: StoryboardShot[]) => {
  vi.spyOn(api, 'storyboard').mockResolvedValue(board(shots))
  vi.spyOn(api, 'figuren').mockResolvedValue([{ id: 'f', name: 'Granny', vorlage_id: 'v' } as Figur])
  await show(<StoryboardPage active id="s" showMenuButton={false} onOpenDrawer={no} onOpen={no} />)
}

it('a storyboard takes as long as its pictures do on this computer, with a photo by the model that can use it', async () => {
  await page([shot('1'), shot('2')])
  expect(host.textContent).toContain('The images take about 17 min')
  act(() => root.unmount())
  root = createRoot(host)
  set({ status: images({ references: true, changes: { referenz: { id: 'x', name: 'Other model', seconds: 60 } } }) })
  await page([shot('1'), shot('2', { prompt: '@granny at the window' })])
  expect(host.textContent).toContain('The images take about 9 min')
  expect(host.textContent).toContain('made by Other model')
})

it('says which picture no longer fits its scene and makes it again from the same beginning', async () => {
  const make = vi.spyOn(api, 'renderStoryboard').mockResolvedValue({ storyboard: board([]), gestartet: 1 })
  const done = { job_id: 'one', state: 'fertig' } as const
  await page([shot('1', { ...done, image_id: 'i1', image: image('i1') }), shot('2', { ...done, image_id: 'i2', image: image('i2'), veraltet: true })])
  expect(host.textContent).toContain('You changed a scene.')
  expect(host.querySelectorAll('.sb-outdated')).toHaveLength(1)
  await act(async () => host.querySelector<HTMLButtonElement>('.sb-outdated button')!.click())
  expect(make).toHaveBeenCalledWith('s', { shot_ids: ['2'], neuer_seed: false })
})

it('prints the story: its title, then each scene with its picture and its words', async () => {
  HTMLImageElement.prototype.decode = async () => {}
  const print = vi.fn()
  vi.stubGlobal('print', print)
  await page([shot('1', { job_id: 'one', state: 'fertig', image_id: 'i1', image: image('i1') }), shot('2')])
  await press('Print or save as PDF')
  expect(print).toHaveBeenCalledTimes(1)
  const book = document.querySelector('.sb-book')!
  expect(book.querySelector('h1')!.textContent).toBe('The fox')
  expect([...book.querySelectorAll('.sb-book__page')].map((p) => [p.querySelector('img')?.getAttribute('src') ?? null, p.textContent])).toEqual([['/media/i1.png', 'Scene 1Words 1'], [null, 'Scene 2Words 2']])
})

it('prints what was just typed, and nothing while a scene has no description', async () => {
  HTMLImageElement.prototype.decode = async () => {}
  const print = vi.fn()
  vi.stubGlobal('print', print)
  vi.spyOn(api, 'patchStoryboard').mockImplementation(async (_id, body) => board(body.shots!.map((s, i) => ({ ...shots[i], ...s }) as StoryboardShot)))
  const shots = [shot('1', { job_id: 'one', state: 'fertig', image_id: 'i1', image: image('i1') })]
  await page(shots)
  await press('Scenes')
  const type = (name: string, text: string) => act(async () => {
    const field = [...host.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('.sb-shot input, .sb-shot textarea')].find((f) => f.className.includes(name))!
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value')!.set!.call(field, text)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await type('sb-shot__desc', 'Words of now')
  await press('Print or save as PDF')
  expect(print).toHaveBeenCalledTimes(1)
  expect(document.querySelector('.sb-book')!.textContent).toContain('Words of now')
  // not saved for another reason: that is said, not that a description is missing
  vi.mocked(api.patchStoryboard).mockRejectedValueOnce(new Error('The disk is full.'))
  await type('sb-shot__desc', 'Later words')
  await press('Print or save as PDF')
  expect(print).toHaveBeenCalledTimes(1)
  expect(document.body.textContent).toContain('Changes not saved: The disk is full.')
  expect(document.body.textContent).not.toContain('Fill it in first.')
  await type('sb-shot__prompt', '')
  await press('Print or save as PDF')
  expect(print).toHaveBeenCalledTimes(1)
  expect(document.body.textContent).toContain('Fill it in first.')
})
