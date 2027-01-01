// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { Settings } from '../api/types'
import { openSettingsAt } from '../state/more'
import { KnowledgeSection } from './Knowledge'
import { LocalApiSection } from './LocalApiSection'
import { ToastProvider } from './ui'
import { setLang } from '../i18n'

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
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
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
  await show(section, 'standard', { uebersprungen: 2200, andere: 4, other_office: 1, gesperrt: true })
  expect(button('Add folder').disabled).toBe(false)
  expect(host.textContent).toContain('2,200 more files are not searched')
  expect(host.textContent).toContain('4 files in other formats. Studio could read 1 of them: save it as .docx')
  expect(host.textContent).toContain('No access to this folder')
})

it.each([
  ['en', 1, '1 file in another format. Save it as .docx, .xlsx, .pptx or PDF, then Studio reads it.'],
  ['en', 3, '3 files in other formats. Save them as .docx, .xlsx, .pptx or PDF, then Studio reads them.'],
  ['de', 1, '1 Datei in einem anderen Format. Speichere sie als .docx, .xlsx, .pptx oder PDF, dann liest Studio sie.'],
] as const)('says in one go what to do with files in other formats when that helps all of them (%s, %i)', async (lang, n, text) => {
  setLang(lang, { persist: false })
  await show(section, 'standard', { andere: n, other_office: n })
  expect(host.textContent).toContain(text)
  setLang('en', { persist: false })
})

it('names the kinds of files it reads', async () => {
  await show(section, 'standard')
  for (const kind of ['PDF', 'LibreOffice', 'RTF', 'tables (CSV)']) expect(host.querySelector('.set-row__hint')!.textContent).toContain(kind)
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

it('looks at the folders again when a source leads here', async () => {
  await show(section, 'standard')
  expect(button('Choose the new place')).toBeUndefined()
  await show(section, 'standard', { fehlt: true, warum: 'This folder is no longer in its place.' })
  expect(button('Choose the new place')).toBeUndefined()
  await act(async () => { openSettingsAt('Knowledge'); await new Promise((r) => setTimeout(r, 20)) })
  expect(host.textContent).toContain('This folder is no longer in its place.')
  expect(button('Choose the new place')).toBeTruthy()
})

it('says what to do about a folder that a link replaced', async () => {
  await show(section, 'standard', { gesperrt: true, ersetzt: true })
  expect(host.textContent).toContain('a link to another place stands where it was')
  expect(host.textContent).not.toContain('No access to this folder')
})

const home = { pfad: '/Users/x', name: 'Home', anzeige: '~', eltern: null, ordner: [{ name: 'Documents', pfad: '/Users/x/Documents' }], mehr: 0, waehlbar: false,
  grund: 'Your whole home folder is too much.', laufwerke: [{ name: 'Archive', pfad: '/Volumes/Archive', netz: false }, { name: 'NAS', pfad: '/Volumes/NAS', netz: true }] }
const drive = { ...home, pfad: '/Volumes/Archive', name: 'Archive', anzeige: 'Archive', ordner: [{ name: 'Contracts', pfad: '/Volumes/Archive/Contracts' }], grund: 'A whole drive is too much.' }
const there = { ...drive, pfad: '/Volumes/Archive/Contracts', name: 'Contracts', anzeige: 'Archive/Contracts', eltern: '/Volumes/Archive', ordner: [], waehlbar: true, grund: null }

/** The server with a drive: what is asked of it, and an answer for the new place of a folder. */
async function withDrive(more: object, moved: () => Response = () => new Response(JSON.stringify(folder))) {
  const posted: [string, unknown][] = []
  await show(section, 'standard')
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      posted.push([path, JSON.parse(String(init.body))])
      return moved()
    }
    const pfad = new URL(path, 'http://x').searchParams.get('pfad')
    const answer = path.startsWith('/api/wissen/durchsuchen') ? { [drive.pfad]: drive, [there.pfad]: there }[pfad ?? ''] ?? home
      : { ordner: [{ ...folder, ...more }], fehler: [], schnellwahl: [{ name: 'Documents', pfad: '/Users/x/Documents' }], status: {} }
    return new Response(JSON.stringify(answer), { headers: { 'content-type': 'application/json' } })
  })
  await act(async () => { root.unmount(); root = createRoot(host) })
  await act(async () => root.render(<ToastProvider>{section}</ToastProvider>))
  await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
  return posted
}
const click = async (text: string) => { await act(async () => button(text).click()) }
const picker = () => host.querySelector('dialog[open].fp-dialog')!

it('shares a folder on another drive, but neither the drive itself nor a network drive', async () => {
  const posted = await withDrive({})
  await click('Add folder')
  expect(picker().textContent).toContain('Your whole home folder is too much.')
  expect(picker().textContent).toContain('NAS is a network drive.')
  expect([...picker().querySelectorAll('.fp-shortcuts button')].map((b) => [b.textContent?.trim(), b.getAttribute('aria-pressed')])).toEqual([
    ['Home folder', 'true'], ['Documents', 'false'], ['Archive', 'false']])
  await act(async () => picker().querySelector<HTMLButtonElement>('[aria-label="Drive Archive"]')!.click())
  expect(picker().textContent).toContain('A whole drive is too much.')
  expect(button('Share this folder').disabled).toBe(true)
  await click('Contracts')
  expect(picker().querySelector('.fp-where')?.textContent).toContain('Archive/Contracts')
  await act(async () => [...picker().querySelectorAll('button')].find((b) => b.textContent === 'Share “Contracts”')!.click())
  expect(posted).toEqual([['/api/wissen/ordner', { pfad: '/Volumes/Archive/Contracts' }]])
})

it('notices a drive that was plugged in or pulled out while another window was in front', async () => {
  await show(section, 'standard')
  await show(section, 'standard', { fehlt: true, warum: 'The drive “Archive” is not connected.' })
  expect(host.textContent).not.toContain('is not connected')
  await act(async () => { window.dispatchEvent(new Event('focus')); await new Promise((r) => setTimeout(r, 20)) })
  expect(host.textContent).toContain('The drive “Archive” is not connected.')
})

it('says why a folder is not there, and takes its new place', async () => {
  let answer = () => new Response(JSON.stringify({ detail: 'You have already shared this folder.' }), { status: 409 })
  const posted = await withDrive({ fehlt: true, warum: 'The drive “Archive” is not connected.' }, () => answer())
  expect(host.querySelector('.kn-folder')?.textContent).toContain('The drive “Archive” is not connected.')
  await click('Choose the new place …')
  expect(picker().querySelector('h2')?.textContent).toBe('Where is “Contracts” now?')
  await act(async () => picker().querySelector<HTMLButtonElement>('[aria-label="Drive Archive"]')!.click())
  await act(async () => [...picker().querySelectorAll<HTMLButtonElement>('.fp-item')][0].click())
  await click('Use “Contracts”')
  expect(picker().textContent).toContain('You have already shared this folder.') // and the window stays open
  answer = () => new Response(JSON.stringify(folder), { headers: { 'content-type': 'application/json' } })
  await click('Use “Contracts”')
  expect(posted.at(-1)).toEqual(['/api/wissen/ordner/f1/ort', { pfad: '/Volumes/Archive/Contracts' }])
  expect(host.querySelector('dialog[open].fp-dialog')).toBeNull()
  expect(document.body.textContent).toContain('Studio has found Contracts again')
})

it.each(['offline', 'enterprise'] as const)('keeps the local API section in %s with the reason', async (mode) => {
  await show(<LocalApiSection active blocked={mode} />, mode)
  expect(host.querySelector('h2, h3')?.textContent).toBe('Local API')
  expect(host.textContent).toContain(mode === 'offline' ? 'Off in the Offline mode' : 'Not available in the Enterprise mode')
  expect(host.querySelector('button, [role=switch]')).toBeNull()
  expect(fetched.filter((p) => p.includes('local-api'))).toEqual([])
})
