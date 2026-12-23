// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { Automations } from './Automations'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
let reply: () => Response
const row = { id: 'x', name: 'Daily', steps: ['Do'], text: 't', profile: 'normal', knowledge: false, minutes: 1440, enabled: true,
  next: 1000, running: false, history: [] as object[] }

beforeEach(async () => {
  vi.useFakeTimers()
  vi.stubGlobal('fetch', async () => reply())
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  await act(async () => root.render(<Automations nodes={[]} busy={false} spec={{ name: '', steps: ['Do'], text: 't', profile: 'normal', knowledge: false }} />))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
const open = () => act(async () => {
  const details = host.querySelector('details')!
  details.open = true
  details.dispatchEvent(new Event('toggle'))
})

it('forgets a failed request once the next one works', async () => {
  reply = () => Response.json({ detail: 'gone' }, { status: 503 })
  await open()
  expect(host.querySelector('[role=alert]')).not.toBeNull()
  reply = () => Response.json([row])
  await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
  expect(host.querySelector('[role=alert]')).toBeNull()
  expect(host.textContent).toContain('Daily · every day')
})

it('says why a due entry waits, what is missing and how a run ended', async () => {
  reply = () => Response.json([{ ...row, waiting: 'battery', history: [
    { at: 5, error: 'No memory' }, { at: 4, text: 'half', truncated: true }, { at: 3, text: '', empty: true }] }])
  await open()
  expect(host.textContent).toContain('runs on battery')
  expect(host.textContent).toContain('Enter a name for the workflow')
  const runs = Array.from(host.querySelectorAll('article > details')).slice(1).map(e => e.textContent)
  expect(runs[0]).toMatch(/Failed.*No memory/)
  expect(runs[1]).toMatch(/Incomplete.*half/)
  expect(runs[2]).toContain('No branch')
})
