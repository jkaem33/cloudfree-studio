// @vitest-environment jsdom
import { act as reactAct } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
const computer = vi.hoisted(() => ({ status: {} as object }))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => ({ status: computer.status }) }))
import { LayerEditor } from './LayerEditor'
import { anyUnsaved, markUnsaved } from '../lib/unsaved'
import { ToastProvider } from './ui'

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

it('says before the click what cutting out still needs on a PC, and loads nothing that cannot run', async () => {
  const model = (more: object) => ({ id: 'birefnet-lite', name: 'BiRefNet lite', state: 'not_installed', size_bytes: 115e6, remaining_bytes: 115e6, missing_bytes: 115e6, requires: [],
    license: { id: 'mit', name: 'MIT', url: 'https://example.org', requires_acceptance: false, accepted: true }, fit: { fit: 'tight', reason: 'close_other_apps', needed_bytes: 11 * 1024 ** 3 }, ...more })
  const show = async (more: object, os = 'windows') => {
    vi.stubGlobal('fetch', async (path: string) => path.startsWith('/media/') ? new Response('x') : Response.json({ models: [model(more)], active: {}, jobs: [], disk_free_bytes: 1e12 }))
    computer.status = { features: { platform: { os, apple_silicon: os === 'macos' } } }
    reactAct(() => root.unmount())
    root = createRoot(host)
    await act(async () => root.render(<LayerEditor url="/media/one.png" />))
    await act(async () => host.querySelector('button')!.click())
  }
  const load = () => Array.from(editor().querySelectorAll('.get-model__ways button')).map(b => b.textContent)
  try {
    await show({})
    expect(editor().textContent).toContain('needs a model of its own')
    expect(load()).toEqual(['Download 115 MB'])
    expect(button('Remove background').disabled).toBe(true)
    await show({ fit: { fit: 'too_large', reason: 'not_enough_memory', needed_bytes: 11 * 1024 ** 3 } })
    expect(load()).toEqual(['Open Models'])
    await show({ state: 'installed' })
    expect([editor().querySelector('.get-model'), button('Remove background').disabled]).toEqual([null, false])
    expect(editor().textContent).toContain('needs about 11 GB of free memory for a moment')
    await show({}, 'macos')
    expect([editor().querySelector('.get-model'), button('Remove background').disabled]).toEqual([null, false])
  } finally { computer.status = {} }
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
    const name = path.split('?')[0].split('/api/workspace/layers')[1]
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

const field = (label: string) => Array.from(editor().querySelectorAll('.layer-crop label')).find(l => l.textContent!.startsWith(label))!.querySelector('input')!
const named = (label: string) => editor().querySelector<HTMLElement>(`[aria-label="${label}"]`)!
const cropSize = () => editor().querySelector('.layer-crop [role=status]')!.textContent

it('crops with a frame: by keyboard, in a fixed shape or with numbers, as one step', async () => {
  await act(async () => button('Crop').click())
  expect(button('Save PNG')).toBeUndefined() // the frame is no part of the picture yet
  await key(named('Bottom right corner'), 'ArrowLeft', { shiftKey: true })
  await key(named('Move the part that stays'), 'ArrowRight')
  expect(['Left', 'Top', 'Right', 'Bottom'].map(edge => field(edge).value)).toEqual(['1', '0', '9', '0'])
  expect(cropSize()).toBe('40 × 30 becomes 30 × 30')
  await act(async () => button('4:3').click())
  expect(cropSize()).toBe('40 × 30')
  await key(named('Left edge'), 'ArrowRight', { shiftKey: true })
  expect(cropSize()).toBe('40 × 30 becomes 30 × 23')
  await act(async () => button('Upright').click())
  expect(button('3:4').getAttribute('aria-pressed')).toBe('true')
  // Numbers count as they are typed, also against the shape
  await set(field('Bottom'), '20')
  expect(button('Free').getAttribute('aria-pressed')).toBe('true')
  expect(cropSize()).toContain('× 10')
  await set(field('Left'), '39')
  await set(field('Right'), '1')
  expect([cropSize(), Array.from(editor().querySelectorAll<HTMLButtonElement>('.layer-crop button')).find(b => b.textContent === 'Crop')!.disabled]).toEqual(['Nothing would be left of the picture.', true])
  await act(async () => button('Square').click())
  await act(async () => Array.from(editor().querySelectorAll<HTMLButtonElement>('.layer-crop button')).find(b => b.textContent === 'Crop')!.click())
  expect(editor().querySelector('.crop-frame')).toBeNull()
  expect([editor().querySelector('canvas')!.width, editor().querySelector('canvas')!.height]).toEqual([30, 30])
  await act(async () => button('Undo').click())
  expect(editor().querySelector('canvas')!.width).toBe(40)
  // the frame is there again, to be corrected
  await act(async () => button('Crop').click())
  expect([cropSize(), button('Square').getAttribute('aria-pressed')]).toEqual(['40 × 30 becomes 30 × 30', 'true'])
})

it('pulls the frame with the mouse or a finger and goes back with Escape', async () => {
  HTMLElement.prototype.setPointerCapture = () => {}
  await act(async () => button('Crop').click())
  const hold = named('Right edge')
  // the picture is shown at half its size
  hold.closest<HTMLElement>('.layer-sheet')!.getBoundingClientRect = () => ({ width: 20, height: 15 }) as DOMRect
  const pointer = (type: string, clientX: number) => act(async () => { hold.dispatchEvent(Object.assign(new MouseEvent(type, { bubbles: true, clientX }), { pointerId: 1, isPrimary: true })) })
  await pointer('pointerdown', 20)
  await pointer('pointermove', 15)
  expect(cropSize()).toBe('40 × 30 becomes 30 × 30')
  expect((await key(hold, 'Escape')).defaultPrevented).toBe(true)
  expect(cropSize()).toBe('40 × 30')
})

it('offers room for a picture that is larger than the area', async () => {
  size = { width: 80, height: 20 }
  await add('wide.png')
  const area = () => [editor().querySelector('canvas')!.width, editor().querySelector('canvas')!.height]
  expect(editor().textContent).toContain('“wide.png” is larger than the picture area (40 × 30)')
  await act(async () => button('Enlarge the picture area').click())
  expect(area()).toEqual([80, 30])
  expect(editor().textContent).not.toContain('is larger than')
  await act(async () => button('Undo').click())
  await act(async () => button('Fit the picture in').click())
  expect([area(), slider('Size').value, slider('Y').value]).toEqual([[40, 30], '0.5', '10'])
  expect(editor().textContent).not.toContain('is larger than')
  // The size the person gave it counts, and no area is larger than a saved one may be
  await set(slider('Size'), '0.75')
  await act(async () => button('Enlarge the picture area').click())
  expect(area()).toEqual([60, 30])
  await act(async () => button('Undo').click())
  size = { width: 800, height: 20 }
  await add('strip.png')
  await set(slider('Size'), '8')
  expect(editor().textContent).toContain('“strip.png” is larger than')
  expect(button('Enlarge the picture area')).toBeUndefined()
})

it('says which version it started from, and where the one of another window went', async () => {
  const png = new Uint8Array(33)
  HTMLCanvasElement.prototype.toBlob = ok => ok(new Blob([png], { type: 'image/png' }))
  const calls: string[] = []
  let aside = false
  vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
    if (path === '/api/workspace/layers') return Response.json({ names: [] })
    if (!path.startsWith('/api/workspace/layers/shared?')) return path.startsWith('/media/') ? new Response('x') : Response.json({ models: [], active: {}, jobs: [], earlier: [] })
    calls.push(init.method + ' ' + path.split('?')[1])
    return Response.json({ saved: true, aside }, { headers: { ETag: 'v' + calls.length } })
  })
  const later = () => act(async () => { await new Promise(ok => setTimeout(ok, 900)) })
  await act(async () => root.render(<ToastProvider><Around draft="shared" /></ToastProvider>))
  await act(async () => host.querySelector('button')!.click())
  await add()
  await later()
  aside = true
  await set(slider('X'), '7')
  await later()
  expect(host.textContent).toContain('Another window had put something else here')
  await act(async () => button('Undo').click())
  await act(async () => button('Undo').click())
  await later()
  expect(calls).toEqual(['PUT base=', 'PUT base=v1', 'DELETE base=v2'])
}, 15_000)

it('begins a new picture in the workspace and keeps the one before, also when that fails', async () => {
  const png = new Uint8Array(33), view = new DataView(png.buffer)
  ;[[0, 0x89504e47], [12, 0x49484452], [16, 40], [20, 30]].forEach(([at, value]) => view.setUint32(at, value))
  HTMLCanvasElement.prototype.toBlob = ok => ok(new Blob([png], { type: 'image/png' }))
  type Kept = { layers: { name: string }[] }
  let now: string | undefined, before: { id: string; json: string }[] = [], down = false, count = 0
  vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET', [, id] = path.split('/api/workspace/earlier-layers/')
    path = path.split('?')[0]
    if (down) return Response.json({ detail: 'The disk is full.' }, { status: 507 })
    const aside = () => { if (now) before.unshift({ id: `earlier-${++count}`, json: now }); now = undefined }
    if (path === '/api/workspace/earlier-layers') {
      if (method === 'GET') return Response.json({ earlier: before.map(b => ({ id: b.id, at: new Date().toISOString(), name: (JSON.parse(b.json) as Kept).layers[0].name, layers: 1, width: 40, height: 30 })) })
      const kept = !!now
      aside()
      return Response.json({ kept })
    }
    if (id && method === 'POST') {
      const wanted = before.find(b => b.id === id)!
      aside()
      before = before.filter(b => b !== wanted)
      now = wanted.json
    }
    if (path === '/api/workspace/layers') return Response.json({ names: now ? ['workspace'] : [] })
    if (path === '/api/workspace/layers/workspace') {
      if (method === 'PUT') now = String(init.body)
      else if (method === 'DELETE') now = undefined
      else return new Response(now)
    }
    if (/workspace\/[0-9a-f]{32}$/.test(path) && method === 'GET') return new Response(png)
    return Response.json({ models: [], active: {}, jobs: [] })
  })
  const place = () => <LayerEditor draft="workspace" place />
  await act(async () => root.render(place()))
  const choose = async (input: Element, name: string) => {
    Object.defineProperty(input, 'files', { configurable: true, value: [new File(['x'], name)] })
    await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })) })
  }
  const names = () => Array.from(Array.from(editor().querySelectorAll('label')).find(l => l.textContent!.startsWith('Selected layer'))!.querySelector('select')!.children).map(o => o.textContent)
  const outside = (text: string) => Array.from(host.querySelectorAll('button')).filter(b => !editor().contains(b)).find(b => b.textContent!.startsWith(text))!
  expect(outside('Start with an empty page')).toBeTruthy()
  await choose(host.querySelector('.file-field input')!, 'one.png')
  expect(names()).toEqual(['1 · one.png'])
  // Before the first picture is written: it goes to the disk first, then makes room
  size = { width: 60, height: 90 }
  await choose(button('Start a new picture').nextElementSibling!, 'two.png')
  expect([names(), editor().querySelector('canvas')!.height]).toEqual([['1 · two.png'], 90])
  expect(before.map(b => (JSON.parse(b.json) as Kept).layers[0].name)).toEqual(['one.png'])
  expect(host.textContent).toContain('Earlier pictures')
  // Out of reach: nothing is replaced
  down = true
  await choose(button('Start a new picture').nextElementSibling!, 'three.png')
  expect([names(), alert()]).toEqual([['1 · two.png'], 'The disk is full.'])
  down = false
  // And back again, the present one waits in turn. Nothing is removed by it later
  await act(async () => editor().close())
  size = { width: 40, height: 30 }
  await act(async () => outside('Go on').ownerDocument.querySelector<HTMLElement>('[aria-label="Go on with “one.png”"]')!.click())
  expect([names(), editor().querySelector('canvas')!.height]).toEqual([['1 · one.png'], 30])
  await act(async () => { await new Promise(ok => setTimeout(ok, 900)) })
  expect([(JSON.parse(now!) as Kept).layers[0].name, before.map(b => (JSON.parse(b.json) as Kept).layers[0].name)]).toEqual(['one.png', ['two.png']])
  vi.stubGlobal('confirm', () => true)
  markUnsaved('layers:workspace', false)
}, 15_000)
