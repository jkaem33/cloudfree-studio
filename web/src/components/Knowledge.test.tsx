// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { Settings } from '../api/types'
import { KnowledgeSection } from './Knowledge'
import { LocalApiSection } from './LocalApiSection'
import { ToastProvider } from './ui'

/* Settings › Knowledge and Local API: what a mode forbids is off with a reason, skipped files are named. */

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<typeof import('../state/studio')>()), useStudio: () => studio.value }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root
const folder = { id: 'f1', name: 'Contracts', pfad: '/Users/x/Contracts', hinzugefuegt: '', dateien: 5000, abschnitte: 9, fehler: 0, fehlt: false, gelesen: 5000, offen: 0 }
let fetched: string[]

async function show(node: ReactNode, mode: string, more = {}) {
  studio.value = { connection: 'live', status: { platform: { os: 'macos' }, protection: { mode }, leerlauf: null, features: { knowledge: { available: true } } } }
  vi.stubGlobal('fetch', async (path: string) => {
    fetched.push(path)
    return new Response(JSON.stringify({ ordner: [{ ...folder, ...more }], fehler: [], schnellwahl: [], status: {} }), { headers: { 'content-type': 'application/json' } })
  })
  act(() => root.render(<ToastProvider>{node}</ToastProvider>))
  await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
}
const section = <KnowledgeSection settings={{} as Settings} save={async () => true} row={() => ({ busy: false, saved: false, error: null })} />
const button = (text: string) => [...host.querySelectorAll('button')].find((b) => b.textContent?.includes(text))!

beforeEach(() => {
  fetched = []
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('switches the folder controls off in Enterprise and says why', async () => {
  await show(section, 'enterprise')
  for (const b of [button('Add folder'), button('Look through again')]) {
    expect(b.disabled).toBe(true)
    expect(document.getElementById(b.getAttribute('aria-describedby')!)?.textContent).toContain('Enterprise mode')
  }
})

it('names skipped files, other formats and missing access per folder', async () => {
  await show(section, 'standard', { uebersprungen: 2200, andere: 1, other_office: 1, gesperrt: true })
  expect(button('Add folder').disabled).toBe(false)
  expect(host.textContent).toContain('2,200 more files are not searched')
  expect(host.textContent).toContain('1 file in another format. Studio could read 1 of them: save it as .docx')
  expect(host.textContent).toContain('No access to this folder')
})

it('says how far a folder is read, and reads the rest on a click', async () => {
  await show(section, 'standard', { dateien: 12, gelesen: 12, offen: 8 })
  expect(host.textContent).toContain('12 of 20 files read')
  expect(host.textContent).not.toContain('9 sections')
  await act(async () => button('Read now').click())
  expect(fetched).toContain('/api/wissen/neu-indizieren')
  expect(document.body.textContent).toContain('Cloudfree Studio is reading the folders now.')

  await act(async () => { root.unmount(); root = createRoot(host) })
  await show(section, 'standard', { dateien: 0, abschnitte: 0, gelesen: 0, offen: null })
  expect(host.textContent).toContain('Not read yet')
  expect(host.textContent).not.toContain('0 files')

  await act(async () => { root.unmount(); root = createRoot(host) })
  await show(section, 'standard')
  expect(host.textContent).toContain('5,000 files')
  expect(button('Read now')).toBeUndefined()
  expect(button('Look through again')).toBeTruthy()
})

it('downloads the text recognition for scanned PDFs, then reads them', async () => {
  let state = 'not_installed'
  const posted: string[] = []
  await show(section, 'standard')
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST') posted.push(path)
    if (path.endsWith('/download')) state = 'installed'
    const answer = path.startsWith('/api/models')
      ? path.endsWith('/download') ? { queued: ['pp-ocrv6-small'] } : { id: 'pp-ocrv6-small', state }
      : { ordner: [folder], fehler: [], schnellwahl: [], status: {}, scans: state === 'installed' ? null : { count: 3, model: { id: 'pp-ocrv6-small', size_bytes: 31.2e6 } } }
    return new Response(JSON.stringify(answer), { headers: { 'content-type': 'application/json' } })
  })
  await act(async () => { root.unmount(); root = createRoot(host) })
  await act(async () => root.render(<ToastProvider>{section}</ToastProvider>))
  await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
  expect(host.textContent).toContain('cannot read 3 scanned PDFs yet')
  await act(async () => button('Download text recognition (31 MB)').click())
  await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
  expect(posted).toEqual(['/api/models/pp-ocrv6-small/download', '/api/wissen/neu-indizieren'])
  expect(host.textContent).not.toContain('scanned PDFs yet')
})

it('says what to do about a folder that a link replaced', async () => {
  await show(section, 'standard', { gesperrt: true, ersetzt: true })
  expect(host.textContent).toContain('a link to another place stands where it was')
  expect(host.textContent).not.toContain('No access to this folder')
})

it.each(['offline', 'enterprise'] as const)('keeps the local API section in %s with the reason', async (mode) => {
  await show(<LocalApiSection active blocked={mode} />, mode)
  expect(host.querySelector('h2, h3')?.textContent).toBe('Local API')
  expect(host.textContent).toContain(mode === 'offline' ? 'Off in the Offline mode' : 'Not available in the Enterprise mode')
  expect(host.querySelector('button, [role=switch]')).toBeNull()
  expect(fetched.filter((p) => p.includes('local-api'))).toEqual([])
})
