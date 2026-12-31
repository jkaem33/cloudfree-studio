// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import type { StudioImage } from '../api/types'
import app from '../styles/app.css?raw'
import images from '../styles/images.css?raw'
import { Viewer } from './Viewer'

const studio = vi.hoisted(() => ({
  deleteImage: vi.fn(async () => true), restoreImage: vi.fn(), toggleFavorite: vi.fn(), variantsFromImage: vi.fn(),
  jobs: [], gallery: { images: [] }, status: {},
}))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => studio }))

it('leaves the pictures alone while the image editor is open', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  let narrow = false
  const width = new EventTarget()
  vi.stubGlobal('matchMedia', () => ({ get matches() { return narrow }, addEventListener: width.addEventListener.bind(width), removeEventListener: width.removeEventListener.bind(width) }))
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('createImageBitmap', async () => ({ width: 40, height: 30, close: () => {} }))
  vi.stubGlobal('fetch', async (path: string) => path.startsWith('/media/') ? new Response(new Blob(['x'])) : Response.json({ models: [], active: {}, jobs: [] }))
  const context = new Proxy({}, { get: (_, key) => key === 'getImageData' ? () => ({ data: new Uint8ClampedArray(4) }) : () => ({}), set: () => true })
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context as never)
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new Event('close')) }
  Element.prototype.animate = () => ({ cancel() {}, finished: Promise.resolve() }) as never
  const list = ['a', 'b', 'c'].map(id => ({ id, sheet: id, url: `/media/${id}.png`, thumb_url: `/media/${id}.png`, prompt: id, preset: 'entwurf',
    width: 40, height: 30, seed: 1, created_at: '2026-01-01T00:00:00Z' }) as unknown as StudioImage)
  const onIndex = vi.fn(), onClose = vi.fn()
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  const press = (key: string, at: Element = document.body) => act(async () => {
    at.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
  })
  try {
    await act(async () => root.render(<Viewer list={list} index={1} onIndex={onIndex} onClose={onClose} onUsePrompt={() => {}} onOpenId={() => {}} onOpenImage={() => {}} />))
    await press('ArrowRight')
    expect(onIndex).toHaveBeenCalledWith(2)
    onIndex.mockClear()
    await act(async () => { [...document.querySelectorAll('button')].find(b => b.textContent === 'Image editor')!.click() })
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
  } finally {
    act(() => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  }
})
