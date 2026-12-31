// @vitest-environment jsdom
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { BackupView } from '../api/backup'
import type { Status } from '../api/types'
import { setLang } from '../i18n'
import { ScheduleCards, useSchedules } from './Automations'
import type { ScheduleTools } from './ScheduleEdit'
import { BackupSection } from './BackupSection'
import { DamageNotice } from './DamageNotice'
import { BetriebRow } from './Operations'
import { PersistNotice } from './PersistNotice'
import { SETTINGS_EVENT, ToastProvider } from './ui'

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', () => ({
  useStudio: () => studio.value,
  errorText: (e: unknown) => (e instanceof Error ? e.message : String(e)),
}))

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const idle: BackupView = { allowed: true, reason: null, running: null, last: null, pending: null, restored: null, kept: [], restart: 'manual' }
const calls: { url: string; body: unknown }[] = []
/** Answers by path; the state is what `view` says at that moment. */
let view = idle
let answers: Record<string, unknown> = {}
let host: HTMLElement, root: Root

beforeEach(() => {
  calls.length = 0
  view = idle
  answers = {}
  studio.value = { connection: 'online', status: {} }
  setLang('en')
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  Element.prototype.scrollIntoView = () => undefined
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    calls.push({ url, body: init?.body ? JSON.parse(init.body as string) : null })
    const answer = answers[url.split('?')[0]] ?? view
    return answer instanceof Response ? answer : Response.json(answer)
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
const button = (name: string) => [...document.querySelectorAll('button')].find((b) => b.textContent === name)!
const click = async (name: string) => act(async () => button(name).click())

const folder = { path: '/Volumes/Drive', name: 'Drive', display: '/Volumes/Drive', parent: null, folders: [], more: 0, backup: false, writable: true, places: [] }

it('chooses a folder, shows size and free space, and starts only then', async () => {
  answers['/api/backup/folders'] = folder
  answers['/api/backup/plan'] = { path: '/Volumes/Drive/B', name: 'B', files: 3, bytes: 5e9, needed: 6e9, free: 80e9, same_drive: false }
  await show(<BackupSection active />)
  await click('Back up …')
  await click('Choose this folder')
  expect(host.textContent).toContain('3 files, 5 GB')
  expect(host.textContent).toContain('80 GB')
  expect(calls.map((c) => c.url)).not.toContain('/api/backup/create')
  view = { ...idle, running: { kind: 'create', path: '/Volumes/Drive/B', done: 1, total: 4 } }
  await click('Back up now')
  expect(calls.find((c) => c.url === '/api/backup/create')?.body).toEqual({ path: '/Volumes/Drive' })
  expect(host.querySelector('[role=progressbar]')?.getAttribute('aria-valuenow')).toBe('25')
})

it('does not start a backup that does not fit, and warns about the same drive', async () => {
  answers['/api/backup/folders'] = folder
  answers['/api/backup/plan'] = { path: '/x', name: 'x', files: 1, bytes: 10, needed: 200, free: 100, same_drive: true }
  await show(<BackupSection active />)
  await click('Back up …')
  await click('Choose this folder')
  expect(button('Back up now').disabled).toBe(true)
  expect(host.textContent).toContain('Not enough space there')
  expect(host.textContent).toContain('same drive as Studio')
})

it('asks before a restore and can only use a folder that is a backup', async () => {
  answers['/api/backup/folders'] = folder
  await show(<BackupSection active />)
  await click('Restore …')
  expect(button('Use this backup').disabled).toBe(true)
  answers['/api/backup/folders'] = { ...folder, backup: true, writable: false }
  await click('Cancel')
  await click('Restore …')
  await click('Use this backup')
  expect(calls.map((c) => c.url)).not.toContain('/api/backup/restore')
  await click('Restore')
  expect(calls.find((c) => c.url === '/api/backup/restore')?.body).toEqual({ path: '/Volumes/Drive' })
})

it('opens at home when the drive of the last choice is gone', async () => {
  answers['/api/backup/folders'] = folder
  await show(<BackupSection active />)
  await click('Check …')
  await click('Cancel')
  vi.stubGlobal('fetch', async (url: string) =>
    url.includes('?path=') ? Response.json({ detail: 'gone' }, { status: 404 }) : Response.json({ ...folder, display: '~' }))
  await click('Check …')
  expect(document.querySelector('.fp-where__path')!.textContent).toBe('~')
  expect(document.querySelector('.fp-dialog .error-note')).toBeNull()
})

it.each([['auto', true], ['manual', false]] as const)('a waiting restore with restart %s', async (restart, offered) => {
  view = { ...idle, restart, pending: { from: '/b', created_at: '2026-12-21T10:00:00Z', files: 4 } }
  await show(<BackupSection active />)
  expect(!!button('Restart now')).toBe(offered)
  expect(host.textContent!.includes('Quit Studio and start it again')).toBe(!offered)
  expect(button('Do not restore')).toBeTruthy()
})

it.each([['en', 'It is put in place when Studio starts again.'], ['de', 'Sie wird eingesetzt, wenn Studio neu startet.']] as const)(
  'a waiting restore without a date is a whole sentence (%s)', async (lang, sentence) => {
    setLang(lang)
    view = { ...idle, pending: { from: '/b', created_at: null, files: 4 } }
    await show(<BackupSection active />)
    expect([...host.querySelectorAll('.bk-card p')].map((p) => p.textContent)).toContain(sentence)
  })

it('says why there is no backup in Enterprise', async () => {
  view = { ...idle, allowed: false, reason: 'Stays on the volume.' }
  await show(<BackupSection active />)
  expect(host.textContent).toContain('Stays on the volume.')
  expect(host.querySelectorAll('button')).toHaveLength(0)
})

it('tells after the start where the replaced content is, until it was read', async () => {
  view = { ...idle, restored: { at: '2020-01-01T00:00:00Z', ok: true, kept: '/home/before-restore-1' } }
  await show(<PersistNotice />)
  const alert = document.querySelector('.notice[role=alert]')!
  expect(alert.textContent).toContain('/home/before-restore-1')
  await click('OK')
  expect(document.querySelector('.notice')).toBeNull()
  expect(calls.at(-1)!.url).toBe('/api/backup/seen')
})

it('shows a notice inside an open dialog, where the page behind cannot be used', async () => {
  const dialog = document.body.appendChild(document.createElement('dialog'))
  dialog.open = true
  view = { ...idle, restored: { at: '2020-01-01T00:00:00Z', ok: false, detail: 'Disk full.' } }
  await show(<PersistNotice />)
  expect(dialog.querySelector('.notice')!.textContent).toContain('Disk full.')
  await act(async () => root.render(null))
  dialog.remove()
})

it('announces that the trash deadline deletes images, and keeps them on request', async () => {
  localStorage.removeItem('studio.papierkorbHinweis.v1')
  answers['/api/papierkorb/behalten'] = { count: 2 }
  const due = { count: 2, at: '2030-01-02T10:00:00Z', days: 30 }
  studio.value = { connection: 'online', status: { trash_due: due } }
  await show(<ToastProvider><PersistNotice /></ToastProvider>)
  expect(document.querySelector('.notice')!.textContent).toContain('2 images in the trash of Studio will soon be gone')
  await click('Keep')
  expect(calls.at(-1)!.url).toBe('/api/papierkorb/behalten')
  expect(document.body.textContent).toContain('2 images stay in the trash for 30 more days')
  // OK only hides this notice: another image is news
  await click('OK')
  expect(document.querySelector('.notice')).toBeNull()
  studio.value = { connection: 'online', status: { trash_due: { ...due, count: 3 } } }
  await show(<ToastProvider><PersistNotice /></ToastProvider>)
  expect(document.querySelector('.notice')!.textContent).toContain('3 images')
  // videos follow the same deadline, but only go to the Trash of the computer
  studio.value = { connection: 'online', status: { trash_due: { ...due, videos: 1 } } }
  await show(<ToastProvider><PersistNotice /></ToastProvider>)
  expect(document.querySelector('.notice')!.textContent).toMatch(/2 images and 1 video in .*images cannot be restored, and videos are in the Trash of your computer/)
  studio.value = { connection: 'online', status: { trash_due: { ...due, count: 0, videos: 1 } } }
  await show(<ToastProvider><PersistNotice /></ToastProvider>)
  expect(document.querySelector('.notice')!.textContent).not.toContain('image')
})

it('reminds quietly of a new version after two months, and asks GitHub only on the click', async () => {
  studio.value = { connection: 'online', status: { update: { apply: 'idle', remind: true } } }
  await show(<PersistNotice />)
  const notice = document.querySelector('.notice')!
  expect(notice.getAttribute('role')).toBe('status')
  expect(notice.textContent).toContain('You have not looked for more than two months')
  expect(calls.some((c) => c.url.startsWith('/api/update'))).toBe(false)
  const opened = vi.fn()
  window.addEventListener(SETTINGS_EVENT, opened)
  await click('Look now')
  expect(calls.at(-1)!.url).toBe('/api/update/check')
  expect(opened).toHaveBeenCalledOnce()
  expect(document.querySelector('.notice')).toBeNull()
  window.removeEventListener(SETTINGS_EVENT, opened)

  await show(<PersistNotice key="again" />)
  await click('Later')
  expect(calls.at(-1)!.url).toBe('/api/update/later')
  expect(document.querySelector('.notice')).toBeNull()
})

it('says once that an update went back by itself, and leads to the settings', async () => {
  const update = { apply: 'failed', remind: false, news: { how: 'back', version: '4.1.0', previous: '4.0.1' } }
  studio.value = { connection: 'online', status: { update } }
  await show(<PersistNotice />)
  const notice = document.querySelector('.notice')!
  expect(notice.textContent).toContain('The update to version 4.1.0 did not work')
  expect(notice.textContent).toContain('Studio went back to version 4.0.1 by itself')
  const opened = vi.fn()
  window.addEventListener(SETTINGS_EVENT, opened)
  await click('Open Settings')
  window.removeEventListener(SETTINGS_EVENT, opened)
  expect(opened).toHaveBeenCalledOnce()
  expect(calls.at(-1)!.url).toBe('/api/update/later')
  expect(document.querySelector('.notice')).toBeNull()
  studio.value = { connection: 'online', status: { update: { ...update, news: { ...update.news, how: 'unfinished' } } } }
  await show(<PersistNotice key="again" />)
  expect(document.querySelector('.notice')!.textContent).toContain('go back to version 4.0.1')
})

it('a closed notice about the trash does not hide the one about a new version', async () => {
  const trash_due = { count: 1, at: '2026-12-30T10:00:00Z', days: 30 }
  studio.value = { connection: 'online', status: { trash_due, update: { apply: 'idle', remind: true } } }
  await show(<ToastProvider><PersistNotice /></ToastProvider>)
  expect(document.querySelector('.notice')!.textContent).toContain('1 image')
  await click('OK')
  expect(document.querySelector('.notice')!.textContent).toContain('You have not looked for more than two months')
})

it('shows a damaged schedule with its content and offers only to remove it', async () => {
  answers['/api/workspace/schedules'] = [{ id: 'x', name: 'Odd', steps: [], text: '', minutes: 60, enabled: false, running: false, next: 0, history: [], damaged: { foo: 'bar' } }]
  const Cards = () => <ScheduleCards schedules={useSchedules(true)} tools={{} as ScheduleTools} busy={false} />
  await show(<Cards />)
  const article = host.querySelector('article')!
  expect(article.textContent).toContain('damaged and switched off')
  expect(article.textContent).toContain('"foo": "bar"')
  expect([...article.querySelectorAll('button')].map((b) => b.textContent)).toEqual(['Remove'])
})

it.each([
  [{ models: { drive_missing: '/Volumes/X/models' } }, 'Models drive missing'],
  [{ betrieb: { broken_files: [{ file: 'a.json', copy: 'data/broken/a.json', since: '' }] } }, '1 damaged file'],
])('the sidebar warns: %j', async (extra, text) => {
  const betrieb = {
    power: { source: 'netzteil', percent: 80, charging: false, has_battery: true }, paused: null, pause_kind: null,
    memory: { available: 1, total: 2, pressure: 'normal', swap_used: 0 }, disk: { free: 1, total: 2, min_free: 0 },
    awake: { available: true, active: [] }, night: false, worker: { state: 'idle', restarts: 0, last_restart: null }, broken_chats: [],
  }
  const more = extra as Partial<Status>
  studio.value = { connection: 'online', status: { ...more, betrieb: { ...betrieb, ...more.betrieb } } }
  await show(<BetriebRow />)
  expect(host.querySelector('.engine-row.is-warn')!.textContent).toContain(text)
})

it('says once what could not be read, and the click takes the notice away', async () => {
  const damaged = { texts: ['The chat “Taxes” could not be read.', 'A second thing.', 'A third thing.'], folder: 'data/broken' }
  studio.value = { connection: 'online', status: { damaged } }
  const asked = vi.fn()
  window.addEventListener('studio:more', asked)
  answers['/api/self-check/understood'] = new Response(null, { status: 204 })
  await show(<ToastProvider><DamageNotice /><section><button type="button">next</button></section></ToastProvider>)
  const notice = host.querySelector('.sidebar__broken')!
  expect(notice.textContent).toContain('Taxes')
  expect(notice.textContent).toContain('A second thing.')
  expect(notice.textContent).not.toContain('A third thing.')
  expect(notice.textContent).toContain('One more note is under “What helps?”. Nothing was deleted; what was damaged is in data/broken.')
  const [read, help] = notice.querySelectorAll('button')
  await act(async () => help.click())
  expect(asked).toHaveBeenCalledOnce()
  read.focus()
  await act(async () => read.click())
  expect(calls.map((c) => c.url)).toContain('/api/self-check/understood')
  expect(host.querySelector('.sidebar__broken')).toBeNull()
  window.removeEventListener('studio:more', asked)
})

it('asks for a folder before the automatic backup starts, and shows when the next one comes', async () => {
  const auto = { every: 'off' as const, path: null, keep: 5, keep_choices: [3, 5, 10, 20], last: null, error: null, next: null, connected: null }
  view = { ...idle, auto }
  answers['/api/backup/folders'] = folder
  await show(<BackupSection active />)
  const select = () => host.querySelector<HTMLSelectElement>('select')!
  const pick = (el: HTMLSelectElement, value: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await pick(select(), 'week')
  expect(calls.map((c) => c.url)).not.toContain('/api/backup/auto')
  view = { ...idle, auto: { ...auto, every: 'week', path: '/Volumes/Drive', connected: false, error: 'No room.' } }
  await click('Choose this folder')
  expect(calls.find((c) => c.url === '/api/backup/auto')?.body).toEqual({ every: 'week', path: '/Volumes/Drive' })
  expect(select().value).toBe('week')
  expect(host.textContent).toContain('Waits until the folder or its drive is back')
  expect(host.textContent).toContain('The last try failed: No room.')
  await pick(host.querySelectorAll('select')[1], '3')
  expect(calls.at(-1)?.body).toEqual({ every: 'week', keep: 3 })
})
