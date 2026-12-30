// @vitest-environment jsdom
import { act as reactAct } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
const computer = vi.hoisted(() => ({ status: {} as object }))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => ({ status: computer.status }) }))
import { LayerEditor } from './LayerEditor'
import { anyUnsaved, markUnsaved } from '../lib/unsaved'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

/* The image editor inside another window, as in the viewer and the workspace. */

let host: HTMLElement
let root: Root
/** Like a person: goes on only when the editor has read its pictures. How many turns that takes depends on Node.js. */
async function act(step: () => unknown) {
  await reactAct(async () => { await step() })
  do await reactAct(async () => { await new Promise(ok => setTimeout(ok)) })
  while (host.querySelector('fieldset.layer-tools:disabled'))
}
let size = { width: 40, height: 30 }
const unpacked = vi.fn()
const outer = { close: vi.fn(), cancel: vi.fn() }

// Drafts outlive the editor: every test edits another picture
let picture = 0
function Around({ draft = `picture-${picture}` }: { draft?: string }) {
  return <dialog onClose={outer.close} onCancel={outer.cancel}><LayerEditor key={draft} draft={draft} url="/media/one.png" /></dialog>
}

const slow = <T,>(value: T) => new Promise<T>(ok => setTimeout(ok, 20, value))
beforeEach(async () => {
  picture++
  size = { width: 40, height: 30 }
  outer.close.mockReset()
  outer.cancel.mockReset()
  // jsdom has neither pictures nor a canvas; what is drawn is checked in the browsers
  const context = new Proxy({}, { get: (_, key) => key === 'getImageData' ? () => ({ data: new Uint8ClampedArray(4) }) : () => ({}), set: () => true })
  HTMLCanvasElement.prototype.getContext = (() => context) as never
  vi.stubGlobal('createImageBitmap', async (from: { width?: number; height?: number }) => {
    if (!(from instanceof HTMLCanvasElement)) unpacked()
    return { ...(from instanceof HTMLCanvasElement ? { width: from.width, height: from.height } : size), close: () => {} }
  })
  Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} })
  vi.stubGlobal('Image', class {
    get naturalWidth() { return size.width }
    get naturalHeight() { return size.height }
    set src(_: string) { queueMicrotask(() => (this as { onload?: () => void }).onload?.()) }
  })
  // Plain text: the Response of Node.js 22 cannot read a Blob of jsdom
  vi.stubGlobal('fetch', async (path: string) => path.startsWith('/media/') ? await slow(new Response('x')) : Response.json({ models: [], active: {}, jobs: [] }))
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () {
    if (!this.open) return
    this.open = false
    this.dispatchEvent(new Event('close'))
  }
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  await act(async () => root.render(<Around />))
  await act(async () => host.querySelector('button')!.click())
})
afterEach(() => {
  reactAct(() => root.unmount())
  markUnsaved(`layers:picture-${picture}`, false)
  host.remove()
  vi.unstubAllGlobals()
})

const editor = () => host.querySelector<HTMLDialogElement>('dialog.layer-editor')!
const layers = () => Array.from(editor().querySelectorAll('label')).find(l => l.textContent!.startsWith('Selected layer'))?.querySelector('select')!.children.length ?? 0
const button = (text: string) => Array.from(editor().querySelectorAll('button')).find(b => b.textContent === text)!
const slider = (label: string) => Array.from(editor().querySelectorAll('label')).find(l => l.textContent!.startsWith(label))!.querySelector('input')!
const alert = () => editor().querySelector('[role=alert]')?.textContent
async function set(element: HTMLElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), 'value')!.set!
  await act(async () => { setter.call(element, value); element.dispatchEvent(new Event('input', { bubbles: true })) })
}
async function add(name = 'photo.png') {
  const input = button('Add layer').nextElementSibling as HTMLInputElement
  Object.defineProperty(input, 'files', { configurable: true, value: [new File(['x'], name)] })
  await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })) })
}
async function key(target: Element, name: string, init: KeyboardEventInit = {}) {
  const event = new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true, ...init })
  await act(async () => { target.dispatchEvent(event) })
  return event
}

it('cuts out on Windows and Linux too and says what the numbers mean there', async () => {
  await add()
  expect(editor().textContent).not.toContain('separate parts')
  computer.status = { features: { platform: { os: 'windows', apple_silicon: false } } }
  try {
    await act(async () => root.render(<Around draft="picture-pc" />))
    await act(async () => host.querySelector('button')!.click())
    await add()
    expect(editor().textContent).toContain('separate parts, the largest first')
    expect(button('Cut object out (leaves a transparent hole)')).toBeTruthy()
    // nothing that only a Mac can install
    expect(Array.from(editor().querySelectorAll('summary')).map(s => s.textContent)).not.toContain('Change layer with AI')
  } finally {
    computer.status = {}
    markUnsaved('layers:picture-pc', false)
  }
})

it('does not unpack a picture that says it has hundreds of megapixels, but takes the photo of a phone', async () => {
  unpacked.mockClear()
  size = { width: 20000, height: 20000 }
  await add('huge.png')
  expect(alert()).toContain('200 megapixels')
  expect(unpacked).not.toHaveBeenCalled()
  expect(layers()).toBe(1)
  size = { width: 16320, height: 12240 }
  await add('phone.jpg')
  expect(alert()).toBeUndefined()
  expect(layers()).toBe(2)
})

it('keeps its own close, Escape and cancelled file panel from the window around it', async () => {
  await add()
  await act(async () => { editor().dispatchEvent(new Event('cancel', { cancelable: true })) })
  await act(async () => { editor().querySelector('input[type=file]')!.dispatchEvent(new Event('cancel', { bubbles: true })) })
  await act(async () => editor().close())
  expect(outer.cancel).not.toHaveBeenCalled()
  expect(outer.close).not.toHaveBeenCalled()
  expect(layers()).toBe(2)
})

it('keeps unsaved layers when the viewer shows another picture or closes', async () => {
  await add()
  expect(anyUnsaved()).toBe(true)
  await act(async () => root.render(<Around draft="two" />))
  expect(anyUnsaved()).toBe(true)
  await act(async () => root.render(<Around />))
  expect(host.querySelector('button')!.textContent).toBe('Image editor · not saved')
  await act(async () => host.querySelector('button')!.click())
  expect(layers()).toBe(2)
  vi.stubGlobal('confirm', () => true)
  await act(async () => button('Start again with the original').click())
  expect(layers()).toBe(1)
  expect(anyUnsaved()).toBe(false)
})

it('makes one step of a dragged slider and starts after the picture', async () => {
  expect(button('Undo').disabled).toBe(true)
  await act(async () => { slider('Brightness').dispatchEvent(new Event('pointerdown', { bubbles: true })) })
  for (const value of ['110', '120', '130']) await set(slider('Brightness'), value)
  await act(async () => button('Undo').click())
  expect(slider('Brightness').value).toBe('100')
  expect(button('Undo').disabled).toBe(true)
  await act(async () => button('Redo').click())
  expect(slider('Brightness').value).toBe('130')
  await act(async () => button('Undo').click())
  await set(slider('Contrast'), '90')
  expect(button('Redo').disabled).toBe(true)
  await act(async () => button('Undo').click())
})

it('undoes after a slider but leaves Undo in text fields to the browser', async () => {
  await set(slider('Brightness'), '110')
  const text = slider('Layer name')
  expect((await key(text, 'z', { metaKey: true })).defaultPrevented).toBe(false)
  expect(slider('Brightness').value).toBe('110')
  expect((await key(slider('Brightness'), 'z', { metaKey: true })).defaultPrevented).toBe(true)
  expect(slider('Brightness').value).toBe('100')
})

it('takes Backspace away from the browser, except while typing', async () => {
  expect((await key(editor(), 'Backspace')).defaultPrevented).toBe(true)
  expect((await key(document.body, 'Backspace')).defaultPrevented).toBe(true)
  expect((await key(slider('Layer name'), 'Backspace')).defaultPrevented).toBe(false)
})

it('reduces a large photo and names the limits', async () => {
  size = { width: 8000, height: 6000 }
  await add('large.jpg')
  expect(layers()).toBe(2)
  expect(editor().querySelector('[role=status]')!.textContent).toContain('“large.jpg” was reduced from 8000 × 6000')
  await add()
  await add()
  await add()
  expect(alert()).toContain('64 megapixels')
  size = { width: 1, height: 1 }
  while (layers() < 12) await add()
  expect(button('Add layer').disabled).toBe(true)
})

it('says in plain words that a file is not a picture', async () => {
  vi.stubGlobal('createImageBitmap', async () => { throw new DOMException('The source image could not be decoded.', 'EncodingError') })
  await add('broken.png')
  expect(alert()).toBe('This file cannot be read as a picture. Use PNG, JPEG or WebP.')
})

it('tells the tool around it whether layers are not saved', async () => {
  const dirty = vi.fn()
  await act(async () => root.render(<LayerEditor url="/media/one.png" onDirty={dirty} />))
  await act(async () => host.querySelector('button')!.click())
  expect(dirty).toHaveBeenLastCalledWith(false)
  await add()
  expect(dirty).toHaveBeenLastCalledWith(true)
  await act(async () => button('Undo').click())
  expect(dirty).toHaveBeenLastCalledWith(false)
})

it('keeps its layers across a quit, and lets nothing take their place while they are out of reach', async () => {
  // A small server with one project and its pictures
  const png = new Uint8Array(33)
  const view = new DataView(png.buffer)
  ;[[0, 0x89504e47], [12, 0x49484452], [16, 40], [20, 30]].forEach(([at, value]) => view.setUint32(at, value))
  HTMLCanvasElement.prototype.toBlob = ok => ok(new Blob([png], { type: 'image/png' }))
  const files = new Map<string, BodyInit>(), calls: string[] = []
  let down = false
  vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
    const name = path.split('/api/workspace/layers')[1]
    if (path.startsWith('/media/')) return new Response('x')
    if (name === undefined) return Response.json({ models: [], active: {}, jobs: [] })
    if (name && !name.startsWith('/kept')) return Response.json({}) // of the tests before
    calls.push((init.method ?? 'GET') + ' ' + name.replace(/[0-9a-f]{32}/, 'png'))
    if (down) return Response.json({ detail: 'The disk is full.' }, { status: 507 })
    if (!name) return Response.json({ names: files.has('/kept') ? ['kept'] : [] })
    if (init.method === 'PUT') files.set(name, init.body!)
    else if (init.method === 'DELETE') files.clear()
    else return name === '/kept' ? new Response(files.get(name)) : new Response(png)
    return Response.json({})
  })
  const later = () => act(async () => { await new Promise(ok => setTimeout(ok, 900)) })
  const opener = () => host.querySelector('button')!
  await act(async () => root.render(<Around draft="kept" />))
  await act(async () => opener().click())
  await later()
  expect(calls).toEqual(['GET ']) // the picture alone is nothing to keep
  await add()
  expect(anyUnsaved()).toBe(true)
  await later()
  expect(calls.slice(1)).toEqual(['PUT /kept/png', 'PUT /kept/png', 'PUT /kept'])
  expect(anyUnsaved()).toBe(false)
  expect(editor().querySelector('[role=status]')!.textContent).toContain('also when you quit')
  // A change without a new picture costs only the project
  calls.length = 0
  await set(slider('X'), '7')
  await later()
  expect(calls).toEqual(['PUT /kept'])

  // A new page: nothing is left in it
  vi.resetModules()
  const fresh = await import('./LayerEditor')
  reactAct(() => root.unmount())
  root = createRoot(host)
  const show = () => act(async () => root.render(<fresh.LayerEditor draft="kept" url="/media/one.png" />))
  await show()
  expect(opener().textContent).toBe('Image editor · in progress')
  down = true
  await act(async () => opener().click())
  expect([layers(), alert()]).toEqual([0, 'The disk is full.'])
  down = false
  await act(async () => editor().close())
  await act(async () => opener().click())
  expect(layers()).toBe(2)
  expect(slider('X').value).toBe('7')
  calls.length = 0
  await later()
  expect(calls).toEqual([]) // as it was: nothing to write
  vi.stubGlobal('confirm', () => true)
  await act(async () => button('Start again with the original').click())
  await later()
  expect(calls).toEqual(['DELETE /kept'])
}, 15_000)
