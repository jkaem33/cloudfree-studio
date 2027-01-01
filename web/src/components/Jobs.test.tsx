// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Job, Status } from '../api/types'
import type { TrackedJob } from '../state/studio'
import { FailedCard, QueueBlock, SideJobs } from './Jobs'
import { ToastProvider } from './ui'

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<typeof import('../state/studio')>()), useStudio: () => studio.value }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
const waiting = ['one', 'two'].map((id): TrackedJob => ({
  at: Date.now(),
  job: { id, sheet: `B-${id}`, prompt: id, state: 'wartet', width: 1024, height: 1024, expected_seconds: 300, created_at: '2026-12-16T12:00:00Z' } as Job,
}))
const calls = {
  cancelJob: vi.fn(async () => {}), cancelJobs: vi.fn(async (ids: string[]) => ids), restoreJobs: vi.fn(async () => {}), retryJob: vi.fn(async (job: Job) => job),
}
const button = (text: string) => [...document.querySelectorAll('button')].filter((b) => !b.closest('dialog:not([open])') && (b.getAttribute('aria-label') ?? b.textContent ?? '').includes(text)).at(-1)!
const press = (text: string) => act(async () => button(text).click())
const show = (status: unknown, jobs = waiting) => {
  studio.value = { status: status as Status, jobs, reorderJobs: async () => {}, moveJobNext: async () => {}, ...calls }
  act(() => root.render(
    <ToastProvider>
      <SideJobs onShow={() => {}} />
      <QueueBlock waiting={jobs.map((tracked, i) => ({ tracked, position: i + 1 }))} open onToggle={() => {}} />
    </ToastProvider>,
  ))
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  HTMLElement.prototype.showPopover = () => {}
  HTMLElement.prototype.hidePopover = () => {}
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('says when the waiting pictures are done, but names the reason instead of a time while nothing starts', () => {
  show({ betrieb: { paused: null, pause_kind: null } })
  expect(host.textContent).toContain('all done around')
  show({ betrieb: { paused: 'Only 1.2 GB free', pause_kind: 'platz' } })
  expect(host.textContent).toContain('waiting for free disk space')
  expect(host.querySelector('.side-queue')?.textContent).toContain('disk is full')
  expect(host.textContent).not.toMatch(/around|until/)
})

it('a waiting picture that was cancelled comes back with one click, and all of them go at once after a question', async () => {
  show({ betrieb: { paused: null, pause_kind: null } })
  await press('Cancel B-two')
  expect(calls.cancelJob).toHaveBeenCalledWith('two')
  await press('Undo')
  expect(calls.restoreJobs).toHaveBeenLastCalledWith(['two'])
  await press('Cancel all')
  expect(calls.cancelJobs).not.toHaveBeenCalled()
  const dialog = document.querySelector('dialog[open]')!
  expect(dialog.textContent).toContain('Cancel 2 waiting images?')
  expect(dialog.textContent).not.toContain('night shift')
  await act(async () => [...dialog.querySelectorAll('button')].find((b) => b.textContent === 'Cancel all')!.click())
  expect(calls.cancelJobs).toHaveBeenCalledWith(['one', 'two'])
  await press('Undo')
  expect(calls.restoreJobs).toHaveBeenLastCalledWith(['one', 'two'])
})

it('"Cancel all" says that a night shift ends with it, and the focus stays in the queue', async () => {
  const status = { betrieb: { paused: null, pause_kind: null } }
  const ofTheNight = (tracked: TrackedJob) => ({ ...tracked, job: { ...tracked.job, nachtschicht_id: 'n' } })
  show(status, [waiting[0], ofTheNight(waiting[1])])
  await press('Cancel all')
  const dialog = document.querySelector('dialog[open]')!
  expect(dialog.textContent).toContain('1 of them belongs to the night shift, which then ends without it.')
  // the pictures go with their buttons
  calls.cancelJobs.mockImplementationOnce(async (ids) => { show(status, []); return ids })
  const all = [...dialog.querySelectorAll('button')].find((b) => b.textContent === 'Cancel all')!
  all.focus()
  await act(async () => all.click())
  await vi.waitFor(() => expect(document.activeElement).toBe(host.querySelector('.queue-head__title')))
})

it('pictures that failed for the same reason are one card that names them, with one button for all', async () => {
  const failed = ['one', 'two', 'three'].map((id) => ({ id, sheet: `B-${id}`, prompt: id === 'three' ? 'a boat' : 'a tower in the fog', state: 'fehler', error: 'Not enough memory', width: 768, height: 1344 }) as Job)
  studio.value = calls
  const gone = vi.fn()
  await act(async () => root.render(<ToastProvider><FailedCard jobs={failed} onDismiss={gone} /></ToastProvider>))
  for (const text of ['3 images failed', 'a tower in the fog', 'a boat', 'Not enough memory']) expect(host.textContent).toContain(text)
  expect(host.textContent!.split('Not enough memory')).toHaveLength(2)
  await press('Try all again')
  expect(calls.retryJob).toHaveBeenCalledTimes(3)
})
