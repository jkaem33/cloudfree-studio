// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Job, Status } from '../api/types'
import type { TrackedJob } from '../state/studio'
import { QueueBlock, SideJobs } from './Jobs'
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
const show = (status: unknown) => {
  studio.value = { status: status as Status, jobs: waiting, reorderJobs: async () => {}, moveJobNext: async () => {} }
  act(() => root.render(
    <ToastProvider>
      <SideJobs onShow={() => {}} />
      <QueueBlock waiting={waiting.map((tracked, i) => ({ tracked, position: i + 1 }))} open onToggle={() => {}} />
    </ToastProvider>,
  ))
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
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
