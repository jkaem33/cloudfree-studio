// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { StudioImage } from '../api/types'
import app from '../styles/app.css?raw'
import images from '../styles/images.css?raw'
import { ToastProvider } from './ui'
import { Viewer } from './Viewer'

const studio = vi.hoisted(() => ({
  deleteImage: vi.fn(async () => true), restoreImage: vi.fn(), toggleFavorite: vi.fn(), variantsFromImage: vi.fn(), editImage: vi.fn(),
  jobs: [], gallery: { images: [] }, status: {},
}))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => studio }))

let narrow = false
let width: EventTarget
let host: HTMLElement
let root: Root
const make = (id: string) => ({ id, sheet: id, url: `/media/${id}.png`, thumb_url: `/media/${id}.png`, prompt: id, preset: 'entwurf',
  width: 1024, height: 1024, seed: 1, created_at: '2026-01-01T00:00:00Z' }) as unknown as StudioImage
const list = ['a', 'b', 'c'].map(make)
const button = (text: string) => [...document.querySelectorAll('button')].find(b => b.textContent!.trim() === text)!
const press = (key: string, at: Element = document.body) => act(async () => {
  at.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
})
const show = (index: number, onIndex = vi.fn(), onClose = vi.fn()) => act(async () => root.render(
  <Viewer list={list} index={index} onIndex={onIndex} onClose={onClose} onUsePrompt={() => {}} onOpenId={() => {}} onOpenImage={() => {}} />))

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  narrow = false
  width = new EventTarget()
  studio.status = {}
  vi.stubGlobal('matchMedia', () => ({ get matches() { return narrow }, addEventListener: width.addEventListener.bind(width), removeEventListener: width.removeEventListener.bind(width) }))
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('createImageBitmap', async () => ({ width: 40, height: 30, close: () => {} }))
  vi.stubGlobal('fetch', async (path: string) => path.startsWith('/media/') ? new Response(new Blob(['x'])) : Response.json({ models: [], active: {}, jobs: [] }))
  const context = new Proxy({}, { get: (_, key) => key === 'getImageData' ? () => ({ data: new Uint8ClampedArray(4) }) : () => ({}), set: () => true })
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context as never)
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new Event('close')) }
  Element.prototype.animate = () => ({ cancel() {}, finished: Promise.resolve() }) as never
  Element.prototype.setPointerCapture = () => {}
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  localStorage.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('leaves the pictures alone while the image editor is open', async () => {
  const onIndex = vi.fn(), onClose = vi.fn()
  await show(1, onIndex, onClose)
  await press('ArrowRight')
  expect(onIndex).toHaveBeenCalledWith(2)
  onIndex.mockClear()
  await act(async () => button('Image editor').click())
  expect(document.querySelector('dialog.layer-editor[open]')).not.toBeNull()
  // The rules for the list of actions once reached into the editor and made its save button invisible
  const rules = [...(app + images).replace(/\/\*[^]*?\*\//g, '').matchAll(/([^{}]+)\{/g)].map(rule => rule[1].trim()).filter(rule => rule.includes('.viewer__actions'))
  expect(rules.filter(rule => document.querySelector('.viewer__actions-row > .btn')!.matches(rule)).length).toBeGreaterThan(2)
  expect([...document.querySelectorAll('dialog.layer-editor button')].flatMap(button => rules.filter(rule => button.matches(rule)))).toEqual([])
  for (const key of ['ArrowRight', 'ArrowLeft', 'Backspace', 'Delete', 'e']) {
    // WebKit leaves the focus on the page after a click on a button
    await press(key)
    await press(key, document.querySelector('dialog.layer-editor')!)
  }
  expect([onIndex, onClose, studio.deleteImage].map(f => f.mock.calls.length)).toEqual([0, 0, 0])
  // A cancelled file panel reports `cancel` from inside: neither window closes
  await act(async () => { document.querySelector('dialog.layer-editor input[type=file]')!.dispatchEvent(new Event('cancel', { bubbles: true })) })
  expect(document.querySelector('dialog.layer-editor[open]')).not.toBeNull()
  expect(onClose).not.toHaveBeenCalled()
  // A narrow window hides the details, but not the editor in them; they follow once it is closed
  await act(async () => { narrow = true; width.dispatchEvent(new Event('change')) })
  expect(document.querySelector('dialog.layer-editor[open]')).not.toBeNull()
  await act(async () => document.querySelector<HTMLDialogElement>('dialog.layer-editor')!.close())
  expect(document.querySelector('.viewer__layout')!.classList.contains('has-info')).toBe(false)
})

const field = () => document.querySelector<HTMLTextAreaElement>('.edit-panel textarea')!
const type = (text: string) => act(async () => {
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field(), text)
  field().dispatchEvent(new Event('input', { bubbles: true }))
})
const stroke = (y: number) => act(async () => {
  const canvas = document.querySelector<HTMLCanvasElement>('.mask-canvas')!
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 512, height: 512 }) as DOMRect
  for (const [kind, x] of [['pointerdown', 10], ['pointermove', 60], ['pointerup', 60]] as const)
    canvas.dispatchEvent(new PointerEvent(kind, { clientX: x, clientY: y, bubbles: true, isPrimary: true }))
})

it('keeps a started change with its picture until it is sent', async () => {
  studio.status = { features: { images: { edit: false, inpaint: true } } }
  await show(0)
  await act(async () => button('Change this picture').click())
  await type('a red door')
  // Without paint: the message names nothing that this model does not have
  await act(async () => document.querySelector<HTMLButtonElement>('.edit-panel [type=submit]')!.click())
  expect(document.querySelector('[role=alert]')!.textContent).toBe('First paint over the area in the picture that should change.')
  for (let y = 0; y < 20; y++) await stroke(20 * y)
  await press('Escape', field())
  expect(field()).toBeNull()
  // A look at another picture: its panel is empty
  await show(1)
  await act(async () => button('Change this picture').click())
  expect(field().value).toBe('')
  expect(button('Clear').disabled).toBe(true)
  await show(0)
  await act(async () => button('Change this picture · started').click())
  expect(field().value).toBe('a red door')
  // Every stroke can be taken back, and what is still painted counts as painted
  for (let y = 0; y < 19; y++) await act(async () => button('Back').click())
  expect(button('Clear').disabled).toBe(false)
  await act(async () => button('Back').click())
  expect([button('Back').disabled, button('Clear').disabled]).toEqual([true, true])
  await stroke(100)
  await stroke(200)
  await act(async () => button('Clear').click())
  expect(button('Clear').disabled).toBe(true)
  await act(async () => button('Back').click())
  expect(JSON.parse(localStorage.getItem('studio.text.change.area.a')!).strokes).toEqual(
    [100, 200].map(y => ({ width: 80, points: [20, 2 * y, 120, 2 * y] })))
  HTMLCanvasElement.prototype.toBlob = function (done) { done(new Blob(['mask'])) }
  studio.editImage.mockResolvedValue({ sheet: 'B-1' })
  await act(async () => document.querySelector<HTMLButtonElement>('.edit-panel [type=submit]')!.click())
  expect(studio.editImage).toHaveBeenCalledWith(list[0], 'a red door', expect.any(Blob))
  expect(button('Change this picture')).toBeDefined()
  expect(Object.keys(localStorage).filter(key => key.includes('change'))).toEqual([])
})

const klein = { id: 'flux', name: 'FLUX.2 klein', variant: 'Q4', role: 'image', roles: ['image'], backend: 'sdcpp', edits: true, supported: true,
  requires: [], size_bytes: 7.1e9, remaining_bytes: 7.1e9, missing_bytes: 7.1e9, state: 'not_installed', install: 'missing', fit: { fit: 'good', reason: 'fits_vram' },
  license: { id: 'apache-2.0', name: 'Apache 2.0', url: 'https://example.org', requires_acceptance: false, accepted: false }, job: null }
const panel = () => document.querySelector<HTMLElement>('.edit-panel')!
const onlyAreas = { features: { images: { edit: false, inpaint: true, references: false, img2img: true } } }

it('names the installed model that changes the whole picture, without touching the choice of the standard model', async () => {
  studio.status = { features: { images: { edit: true, inpaint: true, changes: { bearbeiten: { id: 'flux', name: 'FLUX.2 klein', seconds: 18 } } } } }
  await show(0)
  await act(async () => button('Change this picture').click())
  expect(panel().textContent).toContain('FLUX.2 klein does this')
  expect(panel().querySelector('[type=submit]')!.textContent).toContain('17')
  // the marked area stays with the standard model
  const area = [...panel().querySelectorAll<HTMLInputElement>('[type=checkbox]')].at(-1)!
  await act(async () => area.click())
  expect(panel().textContent).not.toContain('FLUX.2 klein does this')
})

it('offers the model for changing a whole picture where none is installed', async () => {
  const sent: string[] = []
  let model = { ...klein }
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      sent.push(path)
      model = { ...model, state: 'downloading', job: { kind: 'download', state: 'running', phase: 'download', bytes_done: 3.55e9, bytes_total: 7.1e9, progress: 0.5 } as never }
    }
    return Response.json(path.startsWith('/api/models') ? { models: [{ ...klein, id: 'hf-x', size_bytes: 1 }, model], active: {}, disk_free_bytes: 1e12 } : {})
  })
  studio.status = onlyAreas
  await show(0)
  await act(async () => button('Change this picture').click())
  expect(panel().textContent).toContain('FLUX.2 klein · 7.1 GB')
  await act(async () => button('Download 7.1 GB').click())
  expect(sent).toEqual(['/api/models/flux/download'])
  expect(panel().querySelector('[role=progressbar]')!.getAttribute('aria-valuenow')).toBe('50')
})

it('asks for the terms of a model before it loads it', async () => {
  const sent: [string, unknown][] = []
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST') sent.push([path, JSON.parse(String(init.body ?? '{}'))])
    return Response.json({ models: [{ ...klein, license: { ...klein.license, name: 'OpenRAIL', requires_acceptance: true } }], active: {}, disk_free_bytes: 1e12 })
  })
  studio.status = onlyAreas
  await show(0)
  await act(async () => button('Change this picture').click())
  await act(async () => button('Download 7.1 GB').click())
  expect(sent).toEqual([])
  await act(async () => document.querySelector<HTMLButtonElement>('dialog.confirm[open] .btn--primary')!.click())
  expect(sent).toEqual([['/api/models/flux/download', { accept_license: true }]])
})

it('changes a picture of any size, and says when the result gets smaller', async () => {
  const cut = { ...make('cut'), width: 824, height: 924 }, large = { ...make('large'), width: 2432, height: 1792 }
  studio.variantsFromImage.mockResolvedValue({ jobs: [{ sheet: 'B-1' }, { sheet: 'B-4' }], photoKept: false })
  for (const img of [cut, large]) {
    await act(async () => root.render(<ToastProvider><Viewer list={[img]} index={0} onIndex={() => {}} onClose={() => {}} onUsePrompt={() => {}} onOpenId={() => {}} onOpenImage={() => {}} /></ToastProvider>))
    expect(button('More like this')).toBeDefined()
    await act(async () => button('Change this picture').click())
    expect(panel().textContent!.includes('gets smaller than this one')).toBe(img === large)
    await act(async () => panel().querySelector<HTMLInputElement>('input[type=checkbox]')!.click()) // more around it
    expect(panel().textContent!.includes('gets smaller than this one')).toBe(img === large)
    await press('Escape', panel())
  }
  await act(async () => button('More like this').click())
  expect(document.body.textContent).toContain('no longer has your photo')
})
