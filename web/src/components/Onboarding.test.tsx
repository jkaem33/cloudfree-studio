// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLang } from '../i18n'

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../state/studio')>()),
  useStudio: () => studio.value,
}))
const { Onboarding } = await import('./Onboarding')
const { MODELS_EVENT } = await import('../state/studio')
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const license = { id: 'own', name: 'Research License', url: 'https://example.invalid', requires_acceptance: true, restricted: true, accepted: false, accepted_at: null }
const chat = { id: 'chat', name: 'Chat', variant: 'Q4', role: 'chat', roles: ['chat'], description: '', license, size_bytes: 10, remaining_bytes: 10, missing_bytes: 10, fit: { fit: 'good', reason: null }, requires: [], install: 'missing', state: 'not_installed', job: null, files: [] }
const preset = (over = {}) => ({ ids: ['chat'], chat: 'chat', image: null, extras: [], engines: [], licenses: ['chat'], download_bytes: 10, remaining_bytes: 10, missing_bytes: 10, fits_disk: true, ...over })
let host: HTMLElement
let root: Root
const calls: string[] = []

beforeEach(() => {
  calls.length = 0
  sessionStorage.clear()
  localStorage.clear()
  setLang('en', { persist: false })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  studio.value = { connection: 'online', patchSettings: async () => {}, status: { models: { needs_setup: true, downloads: [] } } }
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

async function open(over = {}) {
  const p = preset(over)
  const rec = {
    needs_setup: true, onboarding_done: false, backend: 'mlx', disk_free_bytes: 5, chat: [{ id: 'chat', fit: 'good' }], image: [],
    hardware: { arch: 'arm64', ram_bytes: 1, gpus: [], budget: { unified: true }, apple_silicon: true },
    presets: { recommended: p, without_extras: p, minimal: p },
  }
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    return Response.json(url.includes('recommendations') ? rec : { models: [chat], active: { chat: null }, model: chat })
  })
  await act(async () => root.render(<Onboarding onFinish={() => {}} />))
  await act(async () => {})
}
const start = () => [...host.querySelectorAll<HTMLButtonElement>('.ob__foot button')].at(-1)!
const reason = () => document.getElementById(start().getAttribute('aria-describedby')!)?.textContent

it('a blocked download leads to the license and says why next to the button', async () => {
  await open()
  expect(host.textContent).toContain('This license has conditions')
  expect(reason()).toContain('Accept the license above')
  await act(async () => start().click())
  const box = host.querySelector<HTMLInputElement>('input[type=checkbox]')!
  expect(document.activeElement).toBe(box)
  expect(calls.some((c) => c.startsWith('POST'))).toBe(false)
  await act(async () => box.click())
  expect(reason()).toBe('')
  await act(async () => start().click())
  expect(calls).toContain('POST /api/models/chat/download')
})

it('names missing space and a missing connection', async () => {
  await open({ fits_disk: false })
  expect(reason()).toContain('Not enough free space')
  studio.value = { ...studio.value, connection: 'offline' }
  await act(async () => root.render(<Onboarding onFinish={() => {}} />))
  expect(reason()).toContain('does not answer')
})

it('puts the focus into the message field after "Later" and does not promise the setup again', async () => {
  const field = document.body.appendChild(document.createElement('textarea'))
  field.id = 'composer-input'
  await open()
  expect(host.textContent).toContain('You can add models any time under Models.')
  const later = [...host.querySelectorAll('button')].find((b) => b.textContent === 'Later')!
  later.focus()
  await act(async () => later.click())
  expect(host.querySelector('dialog')).toBeNull()
  expect(document.activeElement).toBe(field)
  field.remove()
})

it('starts on the language that is chosen, not on the first one', async () => {
  setLang('de', { persist: false })
  await open()
  expect(document.activeElement!.getAttribute('aria-checked')).toBe('true')
  expect(document.activeElement!.textContent).toBe('Deutsch')
})

/* ---------- a whole set: engine and chat model, image model, an extra ---------- */

const MB = 1e6
type Row = typeof chat & { requires: { id: string; installed: boolean }[] }
const row = (id: string, size: number, over: Record<string, unknown> = {}) =>
  ({ ...chat, id, name: id, license: { ...license, requires_acceptance: false }, size_bytes: size * MB, remaining_bytes: size * MB, missing_bytes: size * MB, ...over }) as Row
const rows = () => [
  row('chat-engine', 100, { role: 'engine', roles: ['engine'], fit: null }),
  row('image-engine', 200, { role: 'engine', roles: ['engine'], fit: null }),
  row('chat', 1000, { requires: [{ id: 'chat-engine', installed: false }] }),
  row('small', 500, { requires: [{ id: 'chat-engine', installed: false }] }),
  row('image', 6000, { role: 'image', roles: ['image'], requires: [{ id: 'image-engine', installed: false }] }),
  row('extra', 700, { role: 'dictation', roles: ['dictation'] }),
]
function set(ids: string[], over: Record<string, unknown> = {}) {
  const bytes = rows().filter((m) => ids.includes(m.id)).reduce((n, m) => n + m.size_bytes, 0)
  const has = (x: string) => (ids.includes(x) ? x : null)
  // unpacking the engine needs room as well: the space is larger than the download
  return { ids, chat: has('chat') ?? has('small'), image: has('image'), extras: ids.filter((x) => x === 'extra'), engines: ids.filter((x) => x.endsWith('engine')),
    licenses: [], download_bytes: bytes, remaining_bytes: bytes, missing_bytes: bytes + 300 * MB, fits_disk: true, ...over }
}
const FULL = ['chat-engine', 'image-engine', 'chat', 'image', 'extra']
let models: Row[]
let active: string | null

async function openSets(presets: Record<string, unknown>, fits: Record<string, string>, image: { id: string; fit: string }[] = [], onFinish = () => {}, platform = 'windows-x64') {
  const rec = {
    platform, needs_setup: true, onboarding_done: false, backend: 'llamacpp', disk_free_bytes: 5e11, image, presets,
    chat: Object.entries(fits).map(([id, fit]) => ({ id, fit })),
    hardware: { arch: 'x64', ram_bytes: 16 * 1024 ** 3, gpus: [], budget: { unified: false }, apple_silicon: false },
  }
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    if (url.includes('recommendations')) return Response.json(rec)
    const id = /models\/([^/]+)\/(?:download|resume)$/.exec(url)?.[1]
    if (id) models = models.map((m) => (m.id === id ? { ...m, state: 'queued', job: { kind: 'download', state: 'queued', bytes_done: 0, bytes_total: m.size_bytes } } as never : m))
    return Response.json(id ? { queued: [id], model: models.find((m) => m.id === id) } : { models, active: { chat: active } })
  })
  await act(async () => root.render(<Onboarding onFinish={onFinish} />))
  await act(async () => {})
}
const names = () => [...host.querySelectorAll('.ob__preset-name')].map((x) => x.textContent)
const hints = () => [...host.querySelectorAll('.ob__preset-hint')].map((x) => x.textContent)
const chosen = () => host.querySelector<HTMLInputElement>('.ob__preset input:checked')!.value
const pick = (name: string) => act(async () => host.querySelector<HTMLInputElement>(`.ob__preset input[value=${name}]`)!.click())
const button = (label: string) => [...host.querySelectorAll<HTMLButtonElement>('.ob__foot button')].find((b) => b.textContent === label)
const downloads = () => calls.filter((c) => c.endsWith('/download')).map((c) => c.split('/').at(-2))
/** The server reports a change of one model. */
const say = (id: string, state: string, job: Record<string, unknown> | null = null) => {
  models = models.map((m) => (m.id === id ? ({ ...m, state, install: state === 'installed' ? 'complete' : 'partial', job } as never) : m))
  const m = models.find((x) => x.id === id)!
  return act(async () => void window.dispatchEvent(new CustomEvent(MODELS_EVENT, { detail: { id, state, install: m.install, verified: state === 'installed', job } })))
}

beforeEach(() => {
  models = rows()
  active = null
})

it('says what a set contains and shows one size for it', async () => {
  await openSets({ recommended: set(FULL), without_extras: set(FULL.slice(0, 4)), minimal: set(['chat-engine', 'small']) }, { chat: 'good', small: 'good' }, [{ id: 'image', fit: 'good' }])
  expect(names()).toEqual(['Recommended', 'Without extras', 'Start small'])
  expect(hints()).toEqual(['Chat, images, dictation and search in your files', 'Chat and images only', 'Only a small chat, ready soonest'])
  expect(host.textContent).not.toContain('graphics card')
  // 8 GB to download, 8.3 GB of space: only the first number is shown
  expect(host.querySelector('.ob__preset-size')!.textContent).toBe('8 GB')
  expect(host.textContent).toContain('Total download: 8 GB')
  expect(start().textContent).toBe('Download 8 GB')
})

it('shows what is still to download, also in the space check', async () => {
  const part = set(FULL, { remaining_bytes: 6000 * MB, missing_bytes: 6300 * MB, fits_disk: false })
  await openSets({ recommended: part, without_extras: part, minimal: set(['chat-engine', 'small']) }, { chat: 'good' }, [{ id: 'image', fit: 'good' }])
  expect(host.querySelector('.ob__preset-size')!.textContent).toBe('6 GB')
  expect(host.textContent).toContain('Still to download: 6 GB of 8 GB')
  expect(start().textContent).toBe('Download 6 GB')
  expect(reason()).toContain('6.8 GB needed')
})

it('stays with the recommended set on a computer without a graphics card and says that it is slow', async () => {
  const small = ['chat-engine', 'small']
  await openSets({ recommended: set([...small, 'extra']), without_extras: set(small), minimal: set(small) }, { small: 'cpu' }, [{ id: 'image', fit: 'cpu' }])
  // "Without extras" would be the same as "Minimal"
  expect(names()).toEqual(['Recommended', 'Start small'])
  expect(hints()).toEqual(['Chat, dictation and search in your files', 'Only a small chat, ready soonest'])
  expect(chosen()).toBe('recommended')
  expect(host.textContent).toContain('answers come more slowly')
  expect(host.textContent).toContain('Images would run on the processor here instead of a graphics card and take minutes each. You can add an image model later under Models.')
  for (const name of ['recommended', 'minimal']) {
    await pick(name)
    expect(host.textContent).not.toContain('Better start small')
  }
})

it('advises Minimal only where its chat model is a smaller one', async () => {
  const sets = { recommended: set(['chat-engine', 'chat', 'extra']), without_extras: set(['chat-engine', 'chat']), minimal: set(['chat-engine', 'small']) }
  await openSets(sets, { chat: 'partial', small: 'partial' }, [{ id: 'image', fit: 'too_large' }])
  expect(chosen()).toBe('minimal')
  expect(host.textContent).not.toContain('Better start small')
  expect(host.textContent).toContain('Images need more memory or a suitable graphics card. With either, you can add an image model later under Models.')
  await pick('recommended')
  expect(host.textContent).toContain('Better start small')
  expect(hints()).toEqual(['Chat, dictation and search in your files', 'Chat only', 'Only a small chat, ready soonest'])
})

it('does not advise a graphics card on a Mac', async () => {
  const small = set(['chat-engine', 'small'])
  await openSets({ recommended: small, without_extras: small, minimal: small }, { small: 'good' }, [{ id: 'image', fit: 'too_large' }], () => {}, 'macos-arm64')
  expect(host.textContent).toContain('Images need more memory than this computer has.')
  expect(host.textContent).not.toContain('graphics card')
})

const three = () => ({ recommended: set(FULL), without_extras: set(FULL.slice(0, 4)), minimal: set(['chat-engine', 'small']) })
const line = () => host.querySelector('.ob__progress-line')!.textContent
const wait = (seconds: number) => act(async () => vi.advanceTimersByTimeAsync(seconds * 1000))
/** 10 MB more every second. */
async function load(id: string, total: number, seconds = 12) {
  for (let s = 0; s <= seconds; s++) {
    await say(id, 'downloading', { kind: 'download', state: 'running', phase: 'download', bytes_done: 10 * s * MB, bytes_total: total * MB, speed_bps: 10 * MB })
    await wait(1)
  }
}

it('shows no time left while the connection stalls', async () => {
  vi.useFakeTimers()
  await openSets(three(), { chat: 'good' }, [{ id: 'image', fit: 'good' }])
  await act(async () => start().click())
  await say('chat-engine', 'installed')
  await load('chat', 1000)
  expect(line()).toContain('min left')
  await wait(20)
  expect(line()).toContain('220 MB of 8 GB')
  expect(line()).not.toContain('left')
  // the bytes come again: it is measured anew
  await load('chat', 1000)
  expect(line()).toContain('min left')
})

it('keeps the time left while a finished file is checked', async () => {
  vi.useFakeTimers()
  await openSets(three(), { chat: 'good' }, [{ id: 'image', fit: 'good' }])
  await act(async () => start().click())
  await say('chat-engine', 'installed')
  await load('chat', 1000)
  await say('chat', 'verifying', { kind: 'download', state: 'running', phase: 'verify', bytes_done: 120 * MB, bytes_total: 1000 * MB, speed_bps: null })
  await wait(30)
  expect(line()).toContain('min left')
})

it('offers to resume a stopped chat model while the rest loads, without a time that would be wrong', async () => {
  vi.useFakeTimers()
  await openSets(three(), { chat: 'good' }, [{ id: 'image', fit: 'good' }])
  await act(async () => start().click())
  for (const id of ['chat-engine', 'image-engine']) await say(id, 'installed')
  await say('chat', 'failed', { kind: 'download', state: 'failed', bytes_done: 0, bytes_total: 1000 * MB, error: { code: 'network', message: '' } })
  await load('image', 6000)
  expect(host.querySelector('[role=alert]')!.textContent).toContain('A download stopped')
  expect(line()).not.toContain('left')
  await act(async () => button('Resume')!.click())
  expect(calls.filter((c) => c.endsWith('/resume'))).toEqual(['POST /api/models/chat/resume'])
  await say('chat', 'queued')
  expect(button('Resume')).toBeUndefined()
  await load('image', 6000)
  expect(line()).toContain('min left')
})

it('loads the chat first, shows the time left and lets the chat start while the rest loads', async () => {
  vi.useFakeTimers()
  const finished = vi.fn()
  await openSets(three(), { chat: 'good' }, [{ id: 'image', fit: 'good' }], finished)
  await act(async () => start().click())
  expect(downloads()).toEqual(['chat-engine', 'chat', 'image-engine', 'image', 'extra'])
  await say('chat-engine', 'installed')
  const loading = (done: number) => ({ kind: 'download', state: 'running', phase: 'download', bytes_done: done * MB, bytes_total: 1000 * MB, speed_bps: 10 * MB })
  await say('chat', 'downloading', loading(0))
  expect(line()).not.toContain('left')
  for (let s = 1; s <= 10; s++) {
    await act(async () => vi.advanceTimersByTimeAsync(1000))
    await say('chat', 'downloading', loading(10 * s))
  }
  // 7800 MB at 10 MB/s
  expect(line()).toContain('about 13 min left')
  expect(host.textContent).not.toContain('The chat is ready')

  active = 'chat'
  await say('chat', 'installed')
  await say('image-engine', 'downloading', loading(0))
  await act(async () => vi.advanceTimersByTimeAsync(400))
  expect(host.querySelector('[role=status].ob__ready')!.textContent).toContain('The chat is ready')
  // the server made it the chat model by itself
  await act(async () => vi.advanceTimersByTimeAsync(3000))
  expect(calls).not.toContain('POST /api/models/active')
  await act(async () => button('Start chatting')!.click())
  expect(finished).toHaveBeenCalledOnce()
  expect(host.querySelector('dialog')).toBeNull()
  expect(calls.some((c) => /pause|cancel/.test(c))).toBe(false)
})

it('asks for the chat model of the set when the server uses another one', async () => {
  vi.useFakeTimers()
  await openSets({ recommended: set(FULL), without_extras: set(FULL), minimal: set(['chat-engine', 'small']) }, { chat: 'good' }, [{ id: 'image', fit: 'good' }])
  await act(async () => start().click())
  await say('chat-engine', 'installed')
  await say('chat', 'installed')
  await act(async () => vi.advanceTimersByTimeAsync(3000))
  expect(calls).toContain('POST /api/models/active')
  expect(host.textContent).not.toContain('The chat is ready')
})

it('asks for the chat model again after an error', async () => {
  vi.useFakeTimers()
  await openSets(three(), { chat: 'good' }, [{ id: 'image', fit: 'good' }])
  await act(async () => start().click())
  const answer = globalThis.fetch
  let asked = 0
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (!url.endsWith('/models/active')) return answer(url, init)
    if (++asked === 1) return Response.json({ detail: 'The chat model is busy.' }, { status: 409 })
    active = 'chat'
    return Response.json({ active: { chat: active }, model: models[2] })
  })
  await say('chat-engine', 'installed')
  await say('chat', 'installed')
  await wait(2)
  expect(asked).toBe(1)
  expect(host.textContent).toContain('The chat model is busy.')
  await wait(5)
  expect(asked).toBe(2)
  expect(host.textContent).not.toContain('The chat model is busy.')
  // the server tells it with the next status
  studio.value = { ...studio.value, status: { models: { needs_setup: true, downloads: [], active_chat: 'chat' } } }
  await act(async () => root.render(<Onboarding onFinish={() => {}} />))
  await wait(6)
  expect(host.textContent).toContain('The chat is ready')
  expect(asked).toBe(2)
})

it('shows the set that is on its way after a reload and resumes only that one', async () => {
  const paused = { kind: 'download', state: 'paused', bytes_done: 0, bytes_total: 1 }
  models = models.map((m) => (['chat-engine', 'small'].includes(m.id) ? ({ ...m, state: 'paused', job: paused } as never) : m))
  await openSets(three(), { chat: 'good' }, [{ id: 'image', fit: 'good' }])
  expect(line()).toContain('of 600 MB')
  await act(async () => button('Resume')!.click())
  expect(calls.filter((c) => c.endsWith('/resume'))).toEqual(['POST /api/models/chat-engine/resume', 'POST /api/models/small/resume'])
})

it('follows a set that another window started, also when its downloads arrive one by one', async () => {
  const queued = { kind: 'download', state: 'queued', bytes_done: 0, bytes_total: 1 }
  const sets = { recommended: set(['chat-engine', 'chat', 'extra']), without_extras: set(['chat-engine', 'chat', 'extra']), minimal: set(['chat-engine', 'chat']) }
  await openSets(sets, { chat: 'good' })
  await say('chat-engine', 'queued', queued)
  await say('chat', 'queued', queued)
  expect(line()).toContain('of 1.1 GB')
  await say('extra', 'queued', queued)
  expect(line()).toContain('of 1.8 GB')
  // later nothing of it is loading any more: the set stays
  for (const id of ['chat-engine', 'chat', 'extra']) await say(id, 'installed')
  expect(host.querySelectorAll('.ob__progress .ob__items li')).toHaveLength(3)
})

/* ---------- the first message does not wait for the large model ---------- */

const withHelper = () => {
  models = [...rows(), row('helper', 200, { role: 'helper', roles: ['helper', 'chat'], requires: [{ id: 'chat-engine', installed: false }] })]
  const full = { ...set([...FULL, 'helper']), chat: 'chat', extras: ['extra', 'helper'] }
  return { recommended: full, without_extras: set(FULL.slice(0, 4)), minimal: set(['chat-engine', 'small']) }
}
const usual = (active: string, llm = 'unloaded') => ({ ...studio.value, status: { llm: { state: llm }, models: { needs_setup: false, downloads: [], active_chat: active } } })

it('loads a small chat model of the set first and lets the chat start with it', async () => {
  vi.useFakeTimers()
  await openSets(withHelper(), { chat: 'good' }, [{ id: 'image', fit: 'good' }])
  expect(host.textContent).toContain('You can chat after about 1 min')
  await act(async () => start().click())
  expect(downloads()).toEqual(['chat-engine', 'helper', 'chat', 'image-engine', 'image', 'extra'])
  await say('chat-engine', 'installed')
  active = 'helper'
  await say('helper', 'installed')
  await wait(1)
  expect(host.textContent).toContain('A small model answers first')
  expect(button('Start chatting')).toBeDefined()
  expect(calls).not.toContain('POST /api/models/active')
})

it('moves the chat to the large model once it is there and nobody waits for an answer', async () => {
  localStorage.setItem('studio.onboarding.nextChat', JSON.stringify({ small: 'helper', big: 'chat' }))
  studio.value = usual('helper', 'ready')
  withHelper()
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url} ${String(init?.body ?? '')}`)
    return Response.json({ models, active: { chat: 'helper' }, model: models[2] })
  })
  const asked = () => calls.filter((c) => c.startsWith('POST /api/models/active'))
  await act(async () => root.render(<Onboarding onFinish={() => {}} />))
  await say('chat', 'installed')
  expect(asked()).toHaveLength(0)
  studio.value = usual('helper')
  await act(async () => root.render(<Onboarding onFinish={() => {}} />))
  expect(asked()).toHaveLength(1)
  expect(asked()[0]).toContain('"id":"chat"')
  studio.value = usual('chat')
  await act(async () => root.render(<Onboarding onFinish={() => {}} />))
  expect(localStorage.getItem('studio.onboarding.nextChat')).toBeNull()
})

it('leaves the chat model alone when the person has chosen another one', async () => {
  localStorage.setItem('studio.onboarding.nextChat', JSON.stringify({ small: 'helper', big: 'chat' }))
  studio.value = usual('small')
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    return Response.json({ models: models.map((m) => ({ ...m, state: 'installed' })), active: { chat: 'small' } })
  })
  await act(async () => root.render(<Onboarding onFinish={() => {}} />))
  await act(async () => {})
  expect(localStorage.getItem('studio.onboarding.nextChat')).toBeNull()
  expect(calls).not.toContain('POST /api/models/active')
})
