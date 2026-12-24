// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { StoryboardPage } from './BigIdeas'
import { NachtschichtPage } from './NightShift'
import { ToastProvider } from './ui'

/* Storyboard and night shift: a long text is written once, not again after every reload. */

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<object>()), useStudio: () => studio.value }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
const nothing = () => {}
const page = { active: true, id: null, showMenuButton: false, onOpenDrawer: nothing, drawerOpen: false, onOpen: nothing }
const show = async (Page: typeof StoryboardPage | typeof NachtschichtPage) => {
  root = createRoot(host)
  await act(async () => root.render(<ToastProvider><Page {...page} /></ToastProvider>))
}
const field = () => host.querySelector('textarea')!
const type = (value: string) => act(async () => {
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field(), value)
  field().dispatchEvent(new Event('input', { bubbles: true }))
})

beforeEach(() => {
  localStorage.clear()
  studio.value = { connection: 'online', settings: {}, status: {}, jobs: [], images: [], view: { projekt: null }, setView: nothing, subscribeJobTransitions: () => nothing, defaultSize: { width: 1024, height: 1024 } }
  vi.stubGlobal('fetch', async () => Response.json([]))
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  host = document.body.appendChild(document.createElement('div'))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it.each([['storyboard', StoryboardPage], ['night shift', NachtschichtPage]])('the text of a new %s survives a reload', async (_, Page) => {
  await show(Page)
  await type('A lighthouse keeper finds a letter')
  act(() => root.unmount())
  await show(Page)
  expect(field().value).toBe('A lighthouse keeper finds a letter')
})

it('keeps the story when Studio refuses it, and drops it once the storyboard is made', async () => {
  const create = vi.spyOn(api, 'createStoryboard').mockRejectedValueOnce(Error('no')).mockResolvedValue({ id: 'sb-1', shots: [] } as never)
  await show(StoryboardPage)
  await type('A lighthouse keeper')
  const submit = () => act(async () => { [...host.querySelectorAll<HTMLButtonElement>('button.btn--primary')].at(-1)!.click(); await new Promise((ok) => setTimeout(ok, 5)) })
  await submit()
  expect([create.mock.calls.length, field().value]).toEqual([1, 'A lighthouse keeper'])
  await submit()
  expect(Object.keys(localStorage).filter((key) => key.startsWith('studio.text.'))).toEqual([])
})

it('opens an empty night shift when the kept text is damaged', async () => {
  localStorage.setItem('studio.text.nightshift', '[{"prompt":5},null]')
  await show(NachtschichtPage)
  expect(field().value).toBe('')
})
