// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { TrashItem } from '../api/types'
import { setLang } from '../i18n'
import { StarFilter, TrashView } from './ImageExtras'
import { ToastProvider } from './ui'

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<typeof import('../state/studio')>()), useStudio: () => studio.value }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
const no = () => {}
const button = (text: string) => [...host.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent ?? '').includes(text))
const press = (text: string, within?: string) => act(async () => (within ? [...host.querySelectorAll<HTMLButtonElement>(`${within} button`)].find((b) => b.textContent!.includes(text)) : button(text))!.click())
const question = () => host.querySelector('dialog')!.textContent
const item = (id: string, bytes: number) => ({ id, image_id: id, sheet: `B-${id}`, prompt: id, url: '/x.png', thumb_url: '/x.webp', width: 4, height: 3, bytes }) as unknown as TrashItem
const reloadTrash = vi.fn(async () => {})

const show = (os: string, items: TrashItem[]) => {
  studio.value = { trash: { items, loaded: true, loading: false, error: null }, reloadTrash, connection: 'online', status: { features: { platform: { os } } } }
  return act(async () => root.render(<ToastProvider><TrashView /></ToastProvider>))
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  HTMLElement.prototype.showPopover = no
  HTMLElement.prototype.hidePopover = no
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setLang('en', { persist: false })
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('empties the trash after a question that names how many, how large and where they go', async () => {
  const gone = vi.spyOn(api, 'emptyTrash').mockResolvedValue({ count: 2, folder: null })
  await show('windows', [item('1', 1_200_000), item('2', 1_300_000)])
  await press('Empty the trash')
  expect(gone).not.toHaveBeenCalled()
  expect(question()).toContain('2 images (2.5 MB) go into the Recycle Bin')
  await press('Empty the trash', 'dialog')
  expect(gone).toHaveBeenCalledWith(['1', '2'])
  expect(reloadTrash).toHaveBeenCalled()
  expect(host.textContent).toContain('2 images are in the Recycle Bin')
})

it('removes a single picture, in the words of each system, and keeps the question open with the reason if that fails', async () => {
  setLang('de', { persist: false })
  await show('linux', [item('1', 1_200_000), item('2', 1_300_000)])
  expect(host.textContent).not.toContain('Finder')
  await press('B-2 endgültig entfernen')
  expect(question()).toContain('Das Bild (1,3 MB) kommt in den Papierkorb deines Computers')
  await show('macos', [item('1', 1_200_000), item('2', 1_300_000)])
  expect(question()).toContain('in den Papierkorb deines Macs')
  const gone = vi.spyOn(api, 'emptyTrash').mockRejectedValueOnce(new Error('Noch offen.')).mockResolvedValue({ count: 1, folder: '/drive/.trash' })
  await press('Endgültig entfernen', 'dialog')
  expect(question()).toContain('Noch offen.')
  await press('Endgültig entfernen', 'dialog')
  expect(gone.mock.calls).toEqual([[['2']], [['2']]])
  expect(host.textContent).toContain('/drive/.trash')
})

it('offers to choose by stars only when a picture has some', async () => {
  const setView = vi.fn()
  const filter = async (sterne: number, rated: number) => {
    studio.value = { view: { sterne }, setView, gallery: { counts: { sterne: rated } } }
    await act(async () => root.render(<StarFilter />))
  }
  await filter(0, 0)
  expect(host.textContent).toBe('')
  await filter(0, 3)
  await press('Choose by stars')
  await press('4 stars or more')
  expect(setView).toHaveBeenCalledWith({ sterne: 4 })
  await filter(4, 0) // the last one lost its stars: the way back stays
  expect(button('now: 4 stars or more')).toBeDefined()
})
