// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { showResult } from '../lib/schedules'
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

const inside = (text: string) => Array.from(host.querySelectorAll<HTMLElement>('button, label')).find(e => e.textContent!.includes(text))!
const pick = (select: Element, value: string) => act(async () => {
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(select, value)
  select.dispatchEvent(new Event('change', { bubbles: true }))
})

it('plans Monday to Friday at a time of day, and says when an entry runs', async () => {
  const sent: { url: string; body: Record<string, unknown> }[] = []
  reply = () => Response.json([{ ...row, minutes: null, at: '07:30', days: [0, 1, 2, 3, 4] },
    { ...row, id: 'y', minutes: null, at: '07:30' }, { ...row, id: 'z', minutes: null, at: '18:00', days: [5, 2] }])
  await act(async () => root.render(<Automations nodes={[]} busy={false} spec={{ name: 'News', steps: ['Do'], text: 't', profile: 'normal', knowledge: false }} />))
  await open()
  const heads = Array.from(host.querySelectorAll('article > strong')).map(e => e.textContent)
  expect(heads[0]).toMatch(/Monday to Friday at 7:30/)
  expect(heads[1]).toMatch(/every day at 7:30/)
  expect(heads[2]).toMatch(/Wed, Sat at 6:00/)

  await pick(host.querySelector('select')!, 'time')
  await act(async () => inside('Monday to Friday').click())
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') sent.push({ url, body: JSON.parse(String(init.body)) })
    return reply()
  })
  await act(async () => inside('Schedule reviewed workflow').click())
  expect(sent[0].body).toMatchObject({ name: 'News', at: '07:30', days: [0, 1, 2, 3, 4], notify: false, approved: true })
  expect(Object.keys(sent[0].body)).not.toContain('minutes')
  await act(async () => inside('Run now').click())
  expect(sent[1].url).toMatch(/\/x\/run$/)
})

it('needs a folder and no input for new files, and hides folders in Enterprise', async () => {
  reply = () => Response.json([])
  const spec = { name: 'Inbox', steps: ['Do'], text: '', profile: 'normal', knowledge: false }
  await act(async () => root.render(<Automations nodes={[]} busy={false} spec={spec} />))
  await open()
  expect(host.textContent).toContain('A schedule always uses the same text')
  await pick(host.querySelector('select')!, 'file')
  expect(host.textContent).toContain('Choose the folder in which new files arrive')
  expect(inside('Schedule reviewed workflow')).toHaveProperty('disabled', true)
  await act(async () => root.render(<Automations nodes={[]} busy={false} locks spec={spec} />))
  expect(host.textContent).not.toContain('Save each result as a file')
  expect(Array.from(host.querySelectorAll('option')).map(o => o.value)).not.toContain('file')
})

it('tells the story of a watched folder and of a run', async () => {
  reply = () => Response.json([{ ...row, minutes: null, watch: { folder: '/h/In', types: ['pdf'] }, next: 0, shown: { watch: '~/In', save: '~/Out' },
    looked: 100, note: { at: 100 }, history: [
      { at: 5, file: 'a.pdf', text: 'x', saved: '~/Out/a.md', late: 3, by_hand: true }, { at: 4, file: 'b.pdf', text: 'y', save_error: 'Not saved' }] },
    { ...row, id: 'y', enabled: false, manual: 5, waiting: 'battery' },
    { ...row, id: 'z', enabled: false, minutes: null, once: '2020-01-01T10:00' }])
  await open()
  const [folder, manual, once] = Array.from(host.querySelectorAll('article'))
  for (const text of ['for each new file in ~/In', 'no new file', 'Saves each result in ~/Out', 'a.pdf', 'Saved as ~/Out/a.md', 'Made up for', 'Started by hand', 'Not saved'])
    expect(folder.textContent).toContain(text)
  expect(manual.textContent).toContain('It waits because the computer runs on battery')
  expect(manual.textContent).toContain('Stop')
  expect(once.textContent).toContain('Has run and is off now')
  expect(once.textContent).not.toContain('Resume')
})

it('opens the result a notification points to', async () => {
  reply = () => Response.json([{ ...row, history: [{ at: 5, text: 'fresh' }] }])
  Element.prototype.scrollIntoView = () => {}
  await act(async () => { showResult('x', 5) })
  const run = host.querySelector<HTMLDetailsElement>('#run-x-5')!
  expect(run.open).toBe(true)
  expect(document.activeElement).toBe(run.querySelector('summary'))
})
