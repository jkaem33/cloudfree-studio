// @vitest-environment jsdom
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Model, ModelList } from '../api/models'
import { setLang } from '../i18n'
import { actionsFor, licenseName, progressLine } from '../lib/models'

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../state/studio')>()),
  useStudio: () => studio.value,
  errorText: (e: unknown) => (e instanceof Error ? e.message : String(e)),
}))

const { LongChatNote } = await import('./ChatExtras')
const { ModelPill } = await import('./ModelPill')
const { ModelsPage } = await import('./Models')
const { LicenseDialog } = await import('./LicenseDialog')
const { SETUP_EVENT, openModelsPage, takePurpose } = await import('../state/models')

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

function model(over: Partial<Model> = {}): Model {
  return {
    id: 'm', name: 'Model', variant: 'Q4', role: 'chat', roles: ['chat'], format: 'gguf', backend: 'llamacpp',
    bundle: 'optional', required: false, vision: false, description: '',
    license: { id: 'apache-2.0', name: 'Apache-2.0', url: 'https://example.invalid/a', requires_acceptance: true, accepted: false, accepted_at: null },
    size_bytes: 1000, remaining_bytes: 1000, missing_bytes: 1000, min_ram_gb: 8, recommended_ram_gb: 8, platforms: ['macos-arm64'], supported: true,
    fit: { fit: 'good', reason: 'fits_unified' }, recommended: false, requires: [], install: 'missing', verified: false,
    state: 'not_installed', job: null, active: false, files: [], path: 'm', source: null,
    ...over,
  }
}

let host: HTMLElement
let root: Root
let list: ModelList
const calls: string[] = []

beforeEach(() => {
  calls.length = 0
  setLang('en', { persist: false })
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  studio.value = { connection: 'online', status: { models: { downloads: [] }, llm: { state: 'unloaded' }, workbench: null } }
  list = {
    catalog: { schema: 1, updated: '', hosts: [] }, platform: 'macos-arm64', backend: 'mlx',
    active: { chat: null, source: 'none', backend: null }, disk_free_bytes: 1e12, models: [],
  }
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    if (init?.method === 'DELETE') {
      const id = url.split('/')[3]
      list = { ...list, models: list.models.filter((m) => m.id !== id), unusable: list.unusable?.filter((x) => x !== id) }
      return Response.json({ id })
    }
    if (url === '/api/models') return Response.json(list)
    return url.startsWith('/api/hardware') ? Response.json({ detail: 'x' }, { status: 500 }) : new Response('{}', { status: 500 })
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})
const show = async (node: ReactNode) => act(async () => root.render(node))
const page = <ModelsPage active showMenuButton={false} onOpenDrawer={() => {}} onBack={() => {}} />
const click = async (find: (b: HTMLButtonElement) => boolean) => act(async () => [...document.querySelectorAll('button')].find(find)!.click())

describe('license step', () => {
  const dialog = (m: Model) => show(<LicenseDialog model={m} busy={false} error={null} onCancel={() => {}} onAccept={() => {}} />)

  it('warns only where the terms limit the use', async () => {
    await dialog(model())
    expect(document.body.textContent).toContain('Apache-2.0')
    expect(document.body.textContent).not.toContain('This license has conditions')
    await dialog(model({ license: { ...model().license, name: 'Research License', restricted: true } }))
    expect(document.body.textContent).toContain('This license has conditions')
  })

  it('asks to check the terms of a community model and links every part', async () => {
    await dialog(model({ id: 'hf-x', license: { ...model().license, name: 'other: tongyi', more: [{ name: 'GPL-3.0', url: 'https://example.invalid/b' }] } }))
    expect(document.body.textContent).toContain('Studio has not checked it')
    expect(document.body.textContent).toContain('author’s own terms (tongyi)')
    expect([...document.querySelectorAll('a')].map((a) => a.getAttribute('href'))).toEqual(['https://example.invalid/a', 'https://example.invalid/b'])
  })

  it('never shows the bare word "other"', () => {
    expect(licenseName('other')).toBe('author’s own terms')
    expect(licenseName('mit')).toBe('mit')
    setLang('de', { persist: false })
    expect(licenseName('Other')).toBe('eigene Bedingungen des Autors')
  })
})

describe('community models', () => {
  it('leave the list once their files are gone', async () => {
    list.models = [model({ id: 'hf-gone', name: 'Gone' }), model({ id: 'hf-here', name: 'Here', install: 'complete', state: 'installed' }), model({ id: 'own', name: 'Catalog' })]
    await show(page)
    const buttons = [...document.querySelectorAll('button')].filter((b) => b.textContent === 'Remove from list')
    expect(buttons.map((b) => b.closest('[data-model-id]')?.getAttribute('data-model-id'))).toEqual(['hf-gone'])
    await click((b) => b.textContent === 'Remove from list')
    expect(calls).toContain('DELETE /api/models/hf-gone/registration')
    expect(host.textContent).not.toContain('Gone')
  })

  it('that do not fit this version are named and can be removed', async () => {
    list.unusable = ['hf-old']
    await show(page)
    expect(host.textContent).toContain('One model you added does not fit this version')
    await click((b) => b.getAttribute('aria-label') === 'Remove hf-old from the list')
    expect(calls).toContain('DELETE /api/models/hf-old/registration')
    expect(host.textContent).not.toContain('does not fit this version')
  })
})

it('files whose entry was lost are named with their size and go to the Trash', async () => {
  const id = 'hf-' + 'c'.repeat(24)
  list.unlisted = [{ id, size_bytes: 2e9 }]
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    if (init?.method === 'DELETE') list = { ...list, unlisted: [] }
    return url === '/api/models' || init?.method === 'DELETE' ? Response.json(list) : new Response('{}', { status: 500 })
  })
  await show(page)
  expect(host.textContent).toContain('its entry in the list was lost')
  expect(host.textContent).toContain('2 GB')
  await click((b) => b.getAttribute('aria-label') === `Move ${id} to the Trash`)
  expect(calls).toContain(`DELETE /api/models/${id}/registration`)
  expect(host.textContent).not.toContain('its entry in the list was lost')
})

describe('the keyboard stays in the row', () => {
  const frame = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)) })
  const button = (text: string) => [...document.querySelectorAll('button')].find((b) => b.textContent === text)!
  const job = (over: object) => ({
    kind: 'download', state: 'running', phase: null, file: null, bytes_done: 10, bytes_total: 1000, progress: 0.01,
    speed_bps: null, eta_seconds: null, error: null, importing: false, started_at: null, finished_at: null, ...over,
  }) as Model['job']
  /** The server's side: every change of the model arrives as an answer or with the next list. */
  const change = (over: Partial<Model>) => { list = { ...list, models: list.models.map((m) => ({ ...m, ...over })) } }

  beforeEach(async () => {
    list.models = [model({ id: 'big', name: 'Big', recommended: true })]
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      if (url.endsWith('/download')) change({ state: 'downloading', install: 'partial', job: job({}) })
      if (url.endsWith('/pause')) change({ state: 'paused', job: job({ state: 'paused' }) })
      if (url.endsWith('/cancel')) change({ state: 'not_installed', install: 'missing', job: null })
      if (url === '/api/models') return Response.json(list)
      return url.startsWith('/api/models/big') ? Response.json(url.endsWith('/download') ? { model: list.models[0] } : list.models[0]) : new Response('{}', { status: 500 })
    })
    await show(page)
    await frame() // the page first puts the focus on its heading
  })

  it('after consent, through the download and after canceling it', async () => {
    button('Download').focus()
    await act(async () => button('Download').click())
    await act(async () => { button('Accept and download').focus(); button('Accept and download').click() })
    await frame()
    expect(document.activeElement).toBe(button('Pause'))
    await act(async () => button('Pause').click()) // this button goes, another one comes
    await frame()
    expect(document.activeElement).toBe(button('Resume'))
    await act(async () => button('Cancel').click())
    await act(async () => { button('Cancel download').focus(); button('Cancel download').click() })
    await frame()
    expect(document.activeElement).toBe(button('Download'))
  })

  it('without pulling back a page that was scrolled on', async () => {
    const focus = vi.spyOn(HTMLElement.prototype, 'focus')
    /** The row is `top` pixels below the upper edge of the window; then its focused button goes. */
    const press = async (top: number, text: string) => {
      const row = document.querySelector<HTMLElement>('[data-model-id="big"]')!
      row.getBoundingClientRect = () => ({ top, bottom: top + 80 }) as DOMRect
      document.dispatchEvent(new Event('scroll'))
      focus.mockClear()
      await act(async () => button(text).click())
      await frame()
      return focus.mock.calls
    }
    button('Download').focus()
    await act(async () => button('Download').click())
    await act(async () => { button('Accept and download').focus(); button('Accept and download').click() })
    await frame()
    expect(await press(-900, 'Pause')).toEqual([[{ preventScroll: true }]])
    expect(document.activeElement).toBe(button('Resume'))
    focus.mockRestore()
  })

  it('and leaves a focus alone that went elsewhere', async () => {
    const heading = document.querySelector<HTMLElement>('#mm-active-title')!
    button('Download').focus()
    heading.focus()
    heading.blur()
    await show(page)
    expect(document.activeElement).toBe(document.body)
  })
})

it('the import section stays open while files are missing and hands the focus on', async () => {
  const files = ['a.bin', 'b.bin'].map((path) => ({ path, size: 3, state: 'missing' as const, present_bytes: 0 }))
  const free = { ...model().license, requires_acceptance: false }
  list.models = [model({ id: 'big', name: 'Big', recommended: true, can_import: true, license: free, files } as Partial<Model>)]
  let finish = () => {}
  vi.stubGlobal('confirm', () => true)
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.includes('/import/')) {
      await new Promise<void>((resolve) => { finish = resolve })
      list = { ...list, models: list.models.map((m) => ({ ...m, install: 'partial', state: 'partial', files: [{ ...files[0], state: 'complete' }, files[1]] })) as Model[] }
      return Response.json(list.models[0])
    }
    return url === '/api/models' ? Response.json(list) : new Response('{}', { status: 500 })
  })
  await show(page)
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)) })
  const section = () => document.querySelector<HTMLDetailsElement>('.local-import')!
  section().open = true
  const input = section().querySelector<HTMLInputElement>('input[type=file]')!
  Object.defineProperty(input, 'files', { value: [new File(['abc'], 'a.bin')] })
  section().querySelector('button')!.focus()
  await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })) })
  // The import disables the button. WebKit then takes the focus away and reports it like a person who leaves
  const pressed = section().querySelector('button')!
  pressed.disabled = true
  await act(async () => { pressed.dispatchEvent(new FocusEvent('focusout', { bubbles: true })) })
  await act(async () => finish())
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)) })
  expect(section().open).toBe(true)
  const left = section().querySelectorAll('.file-field button')
  expect(left).toHaveLength(1)
  expect(document.activeElement).toBe(left[0])
})

it('a model without its engine says so and downloads only the engine', async () => {
  const chat = model({ id: 'chat', name: 'Chat', install: 'complete', state: 'installed', verified: true, remaining_bytes: 0, missing_bytes: 0, active: true, requires: [{ id: 'llama', installed: false }], license: { ...model().license, requires_acceptance: false } })
  list.models = [chat, model({ id: 'llama', name: 'llama.cpp', role: 'engine', roles: ['engine'] })]
  await show(page)
  expect(host.textContent).toContain('Not usable yet: llama.cpp')
  await click((b) => b.textContent === 'Download engine')
  expect(calls).toContain('POST /api/models/chat/download')
})

it('names the chosen chat model before its engine is removed', async () => {
  const chat = model({ id: 'chat', name: 'Chat', install: 'complete', state: 'installed', active: true, requires: [{ id: 'llama', installed: true }] })
  list.active.chat = 'chat'
  list.models = [chat, model({ id: 'llama', name: 'llama.cpp', role: 'engine', roles: ['engine'], install: 'complete', state: 'installed' })]
  await show(page)
  await click((b) => b.textContent === 'Move to Trash' && !!b.closest('[data-model-id="llama"]'))
  expect(document.body.textContent).toContain('The chosen chat model Chat (Q4) needs this engine')
})

it('says why the model in use cannot go, and asks before the only one goes', async () => {
  const here = { install: 'complete', state: 'installed', verified: true, remaining_bytes: 0, missing_bytes: 0 } as const
  const chat = model({ ...here, id: 'chat', name: 'Chat', active: true })
  list.active.chat = 'chat'
  list.models = [chat, model({ ...here, id: 'other', name: 'Other' })]
  await show(page)
  const trash = () => host.querySelector<HTMLButtonElement>('[data-model-id="chat"] .mm-row__actions button')!
  expect(trash().getAttribute('aria-disabled')).toBe('true')
  const why = trash().getAttribute('aria-describedby')!.split(' ').map((id) => document.getElementById(id)!.textContent).join(' ')
  expect(why).toContain('In use right now. To remove it, choose another model first.')
  act(() => trash().click())
  expect(document.querySelector('dialog[open]')).toBeNull()

  act(() => root.unmount())
  root = createRoot(host)
  list.models = [chat]
  await show(page)
  expect(host.textContent).not.toContain('choose another model first')
  await act(async () => trash().click())
  expect(document.querySelector('dialog[open]')!.textContent).toContain('This is your only chat model')
})

describe('finding a model', () => {
  const voice = (over: Partial<Model>) => model({ license: { ...model().license, requires_acceptance: false }, ...over })
  beforeEach(() => {
    setLang('de', { persist: false })
    list.models = [
      voice({ id: 'qwen', name: 'Qwen3.5 2B', fit: { fit: 'cpu', reason: 'cpu_small' }, recommended: true }),
      voice({ id: 'large', name: 'Qwen3.5 9B', fit: { fit: 'cpu', reason: 'cpu_only' } }),
      voice({ id: 'piper', name: 'Kerstin', role: 'tts', roles: ['tts'] }), voice({ id: 'whisper', name: 'Whisper Small', role: 'dictation', roles: ['dictation'] }),
      voice({ id: 'spleeter', name: 'Spleeter', role: 'music', roles: ['music'] }), voice({ id: 'birefnet-lite', name: 'BiRefNet', role: 'vision', roles: ['vision'] }),
      voice({ id: 'yunet-face', name: 'YuNet', role: 'vision', roles: ['vision'] }),
      voice({ id: 'klein', name: 'FLUX', role: 'image', roles: ['image'], fit: { fit: 'cpu', reason: 'cpu_only' }, guide_seconds: 240 }),
      voice({ id: 'z', name: 'Z-Image', role: 'image', roles: ['image'], fit: { fit: 'cpu', reason: 'cpu_only' }, guide_seconds: 540 }),
    ]
  })
  const rows = () => [...host.querySelectorAll('[data-model-id]')].map((r) => r.getAttribute('data-model-id'))
  const search = (text: string) => act(async () => {
    const field = host.querySelector<HTMLInputElement>('.mm-filters input[type=search]')!
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, text)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })

  it('understands what the model is for', async () => {
    await show(page)
    for (const [text, ids] of Object.entries({
      Musik: ['spleeter'], vorlesen: ['piper'], Diktieren: ['whisper'], 'Hintergrund entfernen': ['birefnet-lite'], Übersetzen: ['qwen', 'large'], Stimme: ['piper', 'spleeter'],
      'Stimme und Musik': ['whisper', 'piper', 'spleeter'], Gesicht: ['yunet-face'],
    })) {
      await search(text)
      expect(rows().sort(), text).toEqual([...ids].sort())
    }
  })

  it('goes on looking on Hugging Face with the same word', async () => {
    await show(page)
    await search('Gemma')
    expect(rows()).toEqual([])
    await click((b) => b.textContent === 'Auf Hugging Face nach „Gemma“ suchen')
    expect([...host.querySelectorAll<HTMLInputElement>('input')].some((i) => i.value === 'Gemma')).toBe(true)
    expect(calls.some((c) => c.includes('/api/models/hub'))).toBe(false)
  })

  it('marks and filters the best choice of a computer without a graphics card', async () => {
    await show(page)
    const row = (id: string) => host.querySelector(`[data-model-id="${id}"]`)!.textContent
    expect(row('klein')).toContain('Beste Wahl hier')
    expect(row('klein')).toContain('Ein Bild dauert hier etwa 4 min')
    expect(row('z')).not.toContain('Beste Wahl hier')
    expect(host.querySelectorAll('.is-wait')).toHaveLength(1) // only the large chat model
    await act(async () => host.querySelector<HTMLInputElement>('#mm-filters-more input[type=checkbox]')!.click())
    expect(rows()).not.toContain('large')
    expect(rows()).not.toContain('z')
    expect(rows()).toEqual(expect.arrayContaining(['qwen', 'piper', 'whisper', 'klein']))
  })
})

describe('the long catalog', () => {
  const image = (id: string, over: Partial<Model> = {}) => model({ id, name: id, role: 'image', roles: ['image'], ...over })
  const rest = (group = 'image') => document.querySelector<HTMLDetailsElement>(`#catalog-${group} > .mm-rest`)
  const row = (id: string) => document.querySelector<HTMLElement>(`[data-model-id="${id}"]`)!
  /** The row stands open or sits in an opened disclosure. */
  const shown = (id: string) => !row(id).closest('details:not([open])')
  const toggle = async (open: boolean) =>
    act(async () => {
      rest()!.open = open
      rest()!.dispatchEvent(new Event('toggle'))
    })
  const type = async (text: string) =>
    act(async () => {
      const input = document.querySelector<HTMLInputElement>('.mm-filters input[type=search]')!
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, text)
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })

  beforeEach(() => {
    list.models = [
      image('here', { install: 'complete', state: 'installed' }), image('best', { recommended: true }), image('hf-mine'),
      image('loading', { state: 'downloading', install: 'partial' }), image('one'), image('two'), image('three'),
    ]
  })

  it('shows installed, recommended and own models first, the rest behind one disclosure', async () => {
    await show(page)
    expect(['here', 'best', 'hf-mine', 'loading'].every(shown)).toBe(true)
    expect(['one', 'two', 'three'].some(shown)).toBe(false)
    expect(rest()!.querySelector('summary')!.textContent).toBe('3 more image models')
    setLang('de', { persist: false })
    await show(page)
    expect(rest()!.querySelector('summary')!.textContent).toBe('3 weitere Bildmodelle')
  })

  it('names the whole group when nothing in it stands first, and needs no disclosure without a rest', async () => {
    const large = { fit: { fit: 'too_large', reason: 'not_enough_memory' } } as Partial<Model>
    list.models = [image('one', large), image('two', large), model({ id: 'chat', recommended: true, install: 'complete', state: 'installed' })]
    await show(page)
    expect(rest()!.querySelector('summary')!.textContent).toBe('Show all 2')
    expect(rest('chat')).toBeNull()
  })

  it('a search or filter shows its hits without the disclosure', async () => {
    await show(page)
    await type('two')
    expect(rest()).toBeNull()
    expect(shown('two')).toBe(true)
    await type('')
    expect(shown('two')).toBe(false)
    await act(async () => [...document.querySelectorAll('label')].find((l) => l.textContent!.includes('Only recommended'))!.querySelector('input')!.click())
    expect(rest()).toBeNull()
  })

  it('offers the whole set for this computer as long as there is no chat model', async () => {
    list.models = [image('one'), image('best', { recommended: true }), model({ id: 'chat', recommended: true })]
    const asked = vi.fn()
    window.addEventListener(SETUP_EVENT, asked)
    await show(page)
    expect(document.body.textContent).toContain('Studio picked 2 models for this computer')
    await click((x) => x.textContent === 'See the selection')
    expect(asked).toHaveBeenCalled()
    window.removeEventListener(SETUP_EVENT, asked)
    list.models = list.models.map((m) => (m.id === 'chat' ? { ...m, install: 'complete', state: 'installed' } : m))
    await act(async () => root.unmount())
    root = createRoot(host)
    await show(page)
    expect(document.body.textContent).not.toContain('Studio picked')
  })

  it('opens at the purpose another place asked for, also when it is open already', async () => {
    await show(page)
    await type('nothing like it')
    act(() => openModelsPage('image'))
    await act(async () => new Promise((done) => setTimeout(done, 60)))
    expect(document.activeElement?.id).toBe('catalog-image')
    expect(document.querySelector<HTMLInputElement>('.mm-filters input[type=search]')!.value).toBe('')
    // a plain click handler passes its event: no purpose
    expect(takePurpose()).toBeNull()
    openModelsPage({ type: 'click' })
    expect(takePurpose()).toBeNull()
  })

  it('keeps the filters behind one button that counts and resets them', async () => {
    await show(page)
    const more = document.getElementById('mm-filters-more')!
    const button = () => document.querySelector<HTMLButtonElement>('[aria-controls=mm-filters-more]')!
    expect(more.hidden).toBe(true)
    await click((x) => x === button())
    expect(more.hidden).toBe(false)
    await act(async () => more.querySelector<HTMLInputElement>('input[type=checkbox]')!.click())
    expect(button().textContent).toContain('1 filter active')
    await click((x) => x.textContent === 'Reset filters')
    expect(button().textContent).toBe('Filters')
  })

  it('a row keeps its place and focus while its disclosure is open, and moves up once it closes', async () => {
    const free = { ...model().license, requires_acceptance: false }
    list.models = list.models.map((m) => ({ ...m, license: free }))
    await show(page)
    // the page puts the focus on its heading one frame after it opened
    await act(async () => { await new Promise((resolve) => requestAnimationFrame(resolve)) })
    await toggle(true)
    const star = row('two').querySelector<HTMLElement>('.mm-star')!
    star.focus()
    const done = { ...list.models.find((m) => m.id === 'two')!, install: 'complete' as const, state: 'installed' as const }
    list = { ...list, models: list.models.map((m) => (m.id === 'two' ? done : m)) }
    vi.stubGlobal('fetch', async (url: string) => Response.json(url === '/api/models' ? list : done))
    await act(async () => [...row('two').querySelectorAll('button')].find((b) => b.textContent === 'Download')!.click())
    expect(row('two').textContent).toContain('Installed')
    expect(row('two').closest('.mm-rest')).not.toBeNull()
    expect(document.activeElement).toBe(star)
    await toggle(false)
    expect(row('two').closest('.mm-rest')).toBeNull()
    expect(rest()!.querySelector('summary')!.textContent).toBe('2 more image models')
  })
})

it('the Hub search keeps the focus and says what it found', async () => {
  await show(page)
  await click((b) => b.textContent === 'Find more')
  let answer: object = { repos: ['demo/a', 'demo/b'], files: [] }
  vi.stubGlobal('fetch', async (url: string) => Response.json(url === '/api/models' ? list : answer))
  const input = host.querySelector<HTMLInputElement>('input[aria-label="Hugging Face"]')!
  await act(async () => new Promise((done) => setTimeout(done, 50))) // the page focuses its title when it opens
  input.focus()
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, 'demo')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => input.form!.requestSubmit())
  expect(document.activeElement).toBe(input)
  const said = () => host.querySelector('.set-sec [role=status][tabindex]')
  expect(said()?.textContent).toContain('2 models found')
  answer = { repos: [], files: [], issue: 'revision' }
  await click((b) => b.textContent === 'demo/a')
  expect(document.activeElement).toBe(said())
  expect(said()?.textContent).toContain('current version of a model')
})

it('a failed Hub search takes the older results away', async () => {
  await show(page)
  await click((b) => b.textContent === 'Find more')
  let down = false
  vi.stubGlobal('fetch', async (url: string) => url === '/api/models' ? Response.json(list)
    : down ? Response.json({ detail: 'No connection' }, { status: 502 }) : Response.json({ repos: ['demo/a'], files: [] }))
  const input = host.querySelector<HTMLInputElement>('input[aria-label="Hugging Face"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, 'demo')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => input.form!.requestSubmit())
  expect(host.textContent).toContain('demo/a')
  down = true
  await act(async () => input.form!.requestSubmit())
  expect(host.textContent).toContain('No connection')
  expect(host.textContent).not.toContain('demo/a')
})

it('an import can be canceled, not paused, and shows its progress', () => {
  const m = model({
    state: 'verifying',
    job: {
      kind: 'verify', state: 'running', phase: null, file: 'a.gguf', bytes_done: 1024 ** 3, bytes_total: 2 * 1024 ** 3, progress: 0.5,
      speed_bps: null, eta_seconds: null, error: null, importing: true, started_at: null, finished_at: null,
    },
  })
  expect(actionsFor(m)).toEqual(['cancel'])
  expect(progressLine(m)).toBe('Reading a.gguf from your drive: 1.1 GB of 2.1 GB')
})

it('says that an installed chat model has to be chosen', async () => {
  studio.value = { connection: 'online', status: { models: { downloads: [], needs_setup: false, active_chat: null, choose_chat: true }, llm: { state: 'unloaded' }, workbench: null } }
  await show(<ModelPill stream={null} />)
  expect(host.textContent).toContain('No chat model chosen yet')
  await click((b) => b.className.includes('pill'))
  expect(host.textContent).toContain('select “Use for chat”')
})

it.each([
  ['a model loaded while typing goes even with the idle rule off', { state: 'ready', idle_unload_minutes: 0, unload_at: new Date(Date.now() + 170_000).toISOString() }, 'Frees the memory by itself in ~3 min.'],
  ['without such a time it stays', { state: 'ready', idle_unload_minutes: 0, unload_at: null }, 'Stays in memory until'],
  ['after that no time is named, it can have been a shorter one', { state: 'unloaded', idle_unload_minutes: 15, last_unload_reason: 'leerlauf' }, 'Takes a break and starts with your next message.'],
])('the model display: %s', async (_, llm, hint) => {
  studio.value = { connection: 'online', status: { llm, workbench: 'frei' } }
  await show(<ModelPill stream={null} />)
  await click((b) => b.className.includes('pill'))
  expect(host.querySelector('.mem-legend__hint')!.textContent).toContain(hint)
})

it.each([
  ['a picture', false, ['Image at work', 'Image model at work', 'Chat waits for the image model'], 'Image model'],
  ['a clip', true, ['Making a clip', 'Video model at work', 'Chat waits for the video model'], 'Video model'],
  ['an older server says nothing', undefined, ['Image at work', 'Image model at work', 'Chat waits for the image model'], 'Image model'],
])('the model display names what really runs: %s', async (_, workbench_clip, words, row) => {
  studio.value = { connection: 'online', status: { llm: { state: 'unloaded' }, workbench: 'bild', workbench_clip } }
  await show(<ModelPill stream={null} compact />)
  expect(host.querySelector('.pill__sizer')!.textContent).toBe(words[0])
  expect(host.querySelector('button.pill')!.getAttribute('aria-label')).toContain(words[1])
  await click((b) => b.className.includes('pill'))
  expect([...host.querySelectorAll('.mem-legend dt')].map((e) => e.textContent)).toContain(row)
  await show(<ModelPill key="wide" stream={{ phase: 'waiting' } as never} />)
  expect(host.querySelector('.pill__sizer')!.textContent).toBe(words[2])
})

it('the model display says when the chat runs on the processor, and what to do', async () => {
  const llm = { state: 'ready', idle_unload_minutes: 15, unload_at: null, cpu_reason: 'cuda_runtime_missing' }
  studio.value = { connection: 'online', status: { models: { downloads: [], needs_setup: false, active_chat: 'm' }, llm, workbench: 'frei' } }
  await show(<ModelPill stream={null} />)
  expect(host.querySelector('.pill__sub')!.textContent).toBe('· on the processor')
  await click((b) => b.className.includes('pill'))
  expect(host.querySelector('.pill-pop__models.is-missing')!.textContent).toContain('move llama.cpp to the Trash and download it again')
  studio.value = { connection: 'online', status: { models: { downloads: [], needs_setup: false, active_chat: 'm' }, llm: { ...llm, cpu_reason: null }, workbench: 'frei' } }
  await show(<ModelPill key="gpu" stream={null} />)
  expect(host.textContent).not.toContain('processor')
})

it('the model display follows a running download, also while there is no chat model yet', async () => {
  const downloads = [{ id: 'm', name: 'Model', kind: 'download', state: 'running', progress: 0, bytes_done: 0, bytes_total: 1000 }]
  studio.value = { connection: 'online', status: { models: { downloads, needs_setup: true, active_chat: null }, llm: { state: 'unloaded' }, workbench: null } }
  await show(<ModelPill stream={null} />)
  await click((b) => b.className.includes('pill'))
  const text = () => host.querySelector('.pill-pop__models')!.textContent
  expect(text()).toContain('No chat model installed')
  expect(text()).toContain('Downloading Model · 0%')
  const detail = { id: 'm', state: 'downloading', install: 'partial', verified: false, job: { progress: 0.45 } }
  await act(async () => void window.dispatchEvent(new CustomEvent('studio:models', { detail })))
  expect(text()).toContain('Downloading Model · 45%')
})

it('says when memory is short in a long chat, and does not call the chat full', async () => {
  const note = (tokens: number, memoryShort: boolean) =>
    show(<LongChatNote ctx={{ tokens, limit: 65536, warn_at: 49152 }} onSummarize={() => {}} disabled={false} memoryShort={memoryShort} />)
  await note(30_000, false)
  expect(host.textContent).toBe('')
  await note(5_000, true)
  expect(host.textContent).toBe('')
  await note(30_000, true)
  expect(host.textContent).toContain('Memory is short')
  expect(host.textContent).not.toContain('full')
  await note(65_536, true)
  expect(host.textContent).toContain('This chat is full')
})

it.each([['offline', [], 'switch to Standard'], ['enterprise', [], 'ask your administrator'], ['enterprise', ['m'], 'Download an approved one']])(
  'without a chat model, %s with %j says what is possible there', async (mode, downloads, text) => {
    studio.value = { connection: 'online', status: { enterprise: true, protection: { mode, downloads }, models: { downloads: [] }, llm: { state: 'unloaded' } } }
    list.models = [model({ requires: [{ id: 'llama', installed: false }] }), model({ id: 'llama', name: 'llama.cpp', role: 'engine', roles: ['engine'] })]
    await show(page)
    expect(host.querySelector('.mm-active--none')?.textContent).toContain(text)
    expect(host.querySelector('.mm-active--none')?.textContent).toContain('Import existing files')
    expect(host.textContent?.includes('Also downloads')).toBe(downloads.length > 0)
  })

describe('where a model lies on disk', () => {
  const files = (...names: string[]) => names.map((path) => ({ path, size: 2e9, state: 'complete' as const, present_bytes: 2e9, verified: true }))
  const row = (id: string) => host.querySelector(`[data-model-id="${id}"]`)!
  const image = (id: string, over: Partial<Model> = {}) =>
    model({ id, name: id, role: 'image', roles: ['image'], backend: 'drawthings', state: 'installed', install: 'complete', path: 'modelle/drawthings', ...over })

  it('names the folder and the files, collapsed when there are more than three', async () => {
    list.models = [
      image('wan', { files: files('wan_high.ckpt', 'wan_low.ckpt', 'umt5.ckpt', 'wan_vae.ckpt') }),
      image('turbo', { files: files('turbo.ckpt') }),
      model({ id: 'chat', state: 'installed', install: 'complete', path: 'modelle/chat', files: files('chat.gguf') }),
      image('absent', { state: 'not_installed', install: 'missing', files: files('absent.ckpt') }),
    ]
    await show(page)
    expect(row('wan').querySelector('.mm-loc')!.textContent).toContain('Location: modelle/drawthings')
    expect(row('wan').querySelector('.mm-loc details summary')!.textContent).toBe('4 files')
    expect(row('wan').querySelectorAll('.mm-loc li')).toHaveLength(4)
    expect(row('wan').textContent).toContain('Image and video models of the Draw Things engine share this folder.')
    expect(row('turbo').querySelector('.mm-loc details')).toBeNull()
    expect(row('turbo').querySelector('.mm-loc li')!.textContent).toMatch(/^turbo\.ckpt · .*GB$/)
    expect(row('chat').textContent).toContain('Location: modelle/chat')
    expect(row('chat').textContent).not.toContain('share this folder')
    expect(row('absent').querySelector('.mm-loc')).toBeNull()
  })

  it('says nothing about sharing while only one model is installed there, and speaks German', async () => {
    setLang('de', { persist: false })
    list.models = [image('wan', { files: files('wan.ckpt') })]
    await show(page)
    expect(row('wan').textContent).toContain('Ort: modelle/drawthings')
    expect(row('wan').textContent).not.toContain('gemeinsam')
  })
})
