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
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const license = { id: 'own', name: 'Research License', url: 'https://example.invalid', requires_acceptance: true, restricted: true, accepted: false, accepted_at: null }
const chat = { id: 'chat', name: 'Chat', variant: 'Q4', role: 'chat', roles: ['chat'], description: '', license, size_bytes: 10, missing_bytes: 10, fit: { fit: 'good', reason: null }, requires: [], install: 'missing', state: 'not_installed', job: null, files: [] }
const preset = (over = {}) => ({ ids: ['chat'], chat: 'chat', image: null, extras: [], engines: [], licenses: ['chat'], download_bytes: 10, missing_bytes: 10, fits_disk: true, ...over })
let host: HTMLElement
let root: Root
const calls: string[] = []

beforeEach(() => {
  calls.length = 0
  sessionStorage.clear()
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
})

async function open(over = {}) {
  const p = preset(over)
  const rec = {
    needs_setup: true, onboarding_done: false, backend: 'mlx', disk_free_bytes: 5, chat: [{ id: 'chat', fit: 'good' }],
    hardware: { arch: 'arm64', ram_bytes: 1, gpus: [], budget: { unified: true }, apple_silicon: true },
    presets: { recommended: p, without_extras: p, minimal: p },
  }
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    return Response.json(url.includes('recommendations') ? rec : { models: [chat], active: { chat: null } })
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
