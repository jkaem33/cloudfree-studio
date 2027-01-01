// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { showResult } from '../lib/schedules'
import { NewSchedule, ScheduleCards, useSchedules } from './Automations'
import type { ScheduleTools } from './ScheduleEdit'
import { newSchedule } from './ScheduleForm'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
let reply: () => Response
const row = { id: 'x', name: 'Daily', steps: ['Do'], text: 't', profile: 'normal', knowledge: false, minutes: 1440, enabled: true,
  next: 1000, running: false, history: [] as object[] }

const tools: ScheduleTools = { files: true, listen: false, take: () => {}, nameOf: id => id.toUpperCase(), installed: id => id !== 'gone', pick: ({ choice }) => choice === 'speed' ? 'fast' : undefined,
  settings: (options, change, { model, kept }) => <button type="button" onClick={() => change({ choice: 'speed' })}>{`${options.choice} ${model ?? 'chat'} ${kept ?? '-'}`}</button> }
type Spec = Omit<React.ComponentProps<typeof NewSchedule>['spec'], 'name'> & { name: string }
/** Both parts as the workspace shows them: what is planned already, below it the form. `open`: the tool is on screen. */
function Automations({ spec, open = true, locks }: { spec: Spec; open?: boolean; locks?: boolean }) {
  const schedules = useSchedules(open), [draft, setDraft] = useState(newSchedule)
  return <>
    <ScheduleCards schedules={schedules} tools={tools} busy={false} locks={locks} />
    <NewSchedule schedules={schedules} spec={spec} nodes={[]} graph={false} draft={draft} setDraft={setDraft} busy={false} files={!locks} />
  </>
}
const render = (spec: Partial<Spec> = {}, more: { open?: boolean; locks?: boolean } = {}) => act(async () =>
  root.render(<Automations spec={{ name: '', steps: ['Do'], text: 't', profile: 'normal', knowledge: false, ...spec }} {...more} />))
const call = (text: string) => act(async () => {
  const field = host.querySelector<HTMLInputElement>('.schedule-form input[type=text]')!
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, text)
  field.dispatchEvent(new Event('input', { bubbles: true }))
})

beforeEach(async () => {
  localStorage.clear()
  vi.useFakeTimers()
  vi.stubGlobal('fetch', async () => reply())
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  await render({}, { open: false })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
const open = () => render()

it('forgets a failed request once the next one works', async () => {
  reply = () => Response.json({ detail: 'gone' }, { status: 503 })
  await open()
  expect(host.querySelector('[role=alert]')).not.toBeNull()
  reply = () => Response.json([row])
  await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
  expect(host.querySelector('[role=alert]')).toBeNull()
  expect(host.querySelector('article')!.textContent).toMatch(/^Daily.*every day/)
})

it('sends the id of a damaged entry as one part of the address', async () => {
  const paths: string[] = []
  vi.stubGlobal('confirm', () => true)
  vi.stubGlobal('fetch', async (path: string) => { paths.push(path); return Response.json([{ ...row, id: '../../update/check?x=', enabled: false, damaged: {} }]) })
  await open()
  await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent === 'Remove')!.click())
  expect(paths).toContain('/api/workspace/schedules/..%2F..%2Fupdate%2Fcheck%3Fx%3D/remove')
})

it('says why a due entry waits, what is missing and how a run ended', async () => {
  reply = () => Response.json([{ ...row, waiting: 'battery', history: [
    { at: 5, error: 'No memory' }, { at: 4, text: 'half', truncated: true }, { at: 3, text: '', empty: true }] }])
  await open()
  expect(host.textContent).toContain('runs on battery')
  expect(host.textContent).toContain('Give it a name')
  const runs = Array.from(host.querySelectorAll('article > details')).slice(1).map(e => e.textContent)
  expect(runs[0]).toMatch(/Failed.*No memory/)
  expect(runs[1]).toMatch(/Incomplete.*half/)
  expect(runs[2]).toContain('No branch')
})

it('says that an entry behind a long row of pictures is next, and what a new file waits for', async () => {
  const watch = { folder: '/h/In', types: ['pdf'] }
  reply = () => Response.json([{ ...row, running: true, waiting: 'next' }, { ...row, id: 'y', running: true, waiting: null },
    { ...row, id: 'z', minutes: null, next: 0, watch, waiting: 'busy' }, { ...row, id: 'b', minutes: null, next: 0, watch, waiting: 'battery' }])
  await open()
  const [next, running, busy, battery] = Array.from(host.querySelectorAll('article')).map(e => e.textContent)
  expect(next).toContain('Next in line')
  expect(running).toContain('Running')
  expect(busy).toContain('Due and waiting: Studio is working on something else. After 15 minutes')
  expect(battery).toContain('does not look right now because the computer runs on battery')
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
  await open()
  await call('News')
  const heads = Array.from(host.querySelectorAll('.schedule-when-it-runs')).map(e => e.textContent)
  expect(heads[0]).toMatch(/Monday to Friday at 7:30/)
  expect(heads[1]).toMatch(/every day at 7:30/)
  expect(heads[2]).toMatch(/Wed, Sat at 6:00/)

  await pick(host.querySelector('select')!, 'time')
  await act(async () => inside('Monday to Friday').click())
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') sent.push({ url, body: JSON.parse(String(init.body)) })
    return reply()
  })
  await act(async () => inside('Schedule it').click())
  expect(sent[0].body).toMatchObject({ name: 'News', at: '07:30', days: [0, 1, 2, 3, 4], notify: false, approved: true })
  expect(Object.keys(sent[0].body)).not.toContain('minutes')
  await act(async () => inside('Run now').click())
  expect(sent[1].url).toMatch(/\/x\/run$/)
})

it('needs a folder and no input for new files, and hides folders in Enterprise', async () => {
  reply = () => Response.json([])
  await render({ text: '' })
  await call('Inbox')
  expect(host.textContent).toContain('Put in a text')
  await pick(host.querySelector('select')!, 'file')
  expect(host.textContent).toContain('Choose the folder in which new files arrive')
  expect(inside('Schedule it')).toHaveProperty('disabled', true)
  await render({ text: '' }, { locks: true })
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
  await open()
  const run = host.querySelector<HTMLDetailsElement>('#run-x-5')!
  expect(run.open).toBe(true)
  expect(document.activeElement).toBe(run.querySelector('summary'))
})

/* Changing a schedule */

const type = (element: HTMLInputElement | HTMLTextAreaElement, value: string) => act(async () => {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), 'value')!.set!.call(element, value)
  element.dispatchEvent(new Event('input', { bubbles: true }))
})
const within = (box: Element, text: string) => Array.from(box.querySelectorAll<HTMLElement>('button, label')).find(e => e.textContent!.includes(text))!
/** Answers like the server and keeps what was sent. */
function server(rows: object[]) {
  const sent: { url: string; method: string; body: Record<string, unknown> }[] = []
  Element.prototype.scrollIntoView = () => {}
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (url.includes('/files?')) return Response.json({ files: [{ name: 'b.md', at: 2 }, { name: 'a.md', at: 1 }], count: 2 })
    if (init?.method && init.method !== 'GET') sent.push({ url, method: init.method, body: JSON.parse(String(init.body)) })
    return Response.json(rows)
  })
  return sent
}

it('changes a schedule with everything it has, and keeps what the server did not take', async () => {
  const sent = server([{ ...row, model: 'big', minutes: null, at: '07:30', days: [0], save: { folder: '/h/Out', format: 'docx' }, shown: { save: '~/Out' }, history: [{ at: 5, text: 'fresh', model: 'big' }] }])
  await open()
  const card = () => host.querySelector('article')!
  // the name of the model stands in the details, not in the line of every result
  expect(card().querySelector('#run-x-5 > summary')!.textContent).not.toContain('BIG')
  expect(card().querySelector('#run-x-5')!.textContent).toContain('Written by BIG')
  expect(card().querySelector('#run-x-5')!.textContent).toContain('Copy')
  await act(async () => within(card(), 'Change').click())
  const form = card()
  expect(form.textContent).toContain('Change “Daily”')
  expect(form.textContent).toContain('kept big big')
  const time = form.querySelector<HTMLInputElement>('input[type=time]')!
  expect([form.querySelector('input')!.value, form.querySelector('textarea')!.value, time.value]).toEqual(['Daily', 't', '07:30'])
  await type(time, '08:00')
  // the list goes on following the server, the form does not
  await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
  expect(time.value).toBe('08:00')
  // leaving asks first
  const confirm = vi.fn(() => false)
  vi.stubGlobal('confirm', confirm)
  await act(async () => within(form, 'Cancel').click())
  expect(confirm).toHaveBeenCalledOnce()
  const before = globalThis.fetch
  vi.stubGlobal('fetch', async () => Response.json({ detail: 'That time is over.' }, { status: 422 }))
  await act(async () => within(form, 'Save the changes').click())
  expect(card().querySelector('[role=alert]')!.textContent).toBe('That time is over.')
  expect(time.value).toBe('08:00')
  vi.stubGlobal('fetch', before)
  await act(async () => within(form, 'Save the changes').click())
  expect(sent).toEqual([{ url: '/api/workspace/schedules/x', method: 'PUT', body: { name: 'Daily', steps: ['Do'], text: 't', profile: 'normal', knowledge: false, model: 'big',
    at: '08:00', days: [0], notify: false, save: { folder: '/h/Out', format: 'docx' }, approved: true, picked: [] } }])
  expect(card().querySelector('input[type=time]')).toBeNull()
})

it('lets a schedule read files anew, and says what a run read', async () => {
  const sent = server([{ ...row, minutes: null, at: '07:30', text: '', read: { folder: '/h/Notes', file: 'old.md' }, shown: { read: '~/Notes' },
    history: [{ at: 5, text: 'x', read: ['b.md', 'a.md'], unread: ['c.pdf'], left: 3, file_cut: true }] }])
  await open()
  const card = () => host.querySelector('article')!
  for (const text of ['Reads the file old.md in ~/Notes', '2 files read: b.md, a.md', 'Not readable: c.pdf', '3 older files did not fit in', 'beginning of the last file'])
    expect(card().textContent).toContain(text)
  await act(async () => within(card(), 'Change').click())
  const which = () => Array.from(card().querySelectorAll('select')).find(e => e.textContent!.includes('All files'))!
  // the file it read is gone from the folder, but nobody takes it out of the form in silence
  expect([which().value, ...Array.from(which().options, o => o.value)]).toEqual(['old.md', '', 'old.md', 'b.md', 'a.md'])
  await pick(which(), '')
  expect(card().textContent).toContain('There are 2 files Studio can read. Up to 50 files')
  await act(async () => within(card(), 'Save the changes').click())
  expect(sent[0].body).toMatchObject({ text: '', read: { folder: '/h/Notes' }, at: '07:30' })
  expect(sent[0].body.read).toEqual({ folder: '/h/Notes' })
})

it('says which folder was chosen anew: on another stick it has the same path', async () => {
  const sent = server([{ ...row, minutes: null, at: '07:30', text: '', read: { folder: '/m/Stick/Notes' }, save: { folder: '/m/Stick/Out', format: 'md' }, shown: { read: 'Stick/Notes', save: 'Stick/Out' } }])
  const other = globalThis.fetch, asked: string[] = []
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    asked.push(url)
    return url.startsWith('/api/wissen') ? Response.json({ pfad: '/m/Stick/Notes', name: 'Notes', anzeige: 'Stick/Notes', eltern: null, ordner: [], mehr: 0, waehlbar: true }) : other(url, init)
  })
  await open()
  const card = () => host.querySelector('article')!
  await act(async () => within(card(), 'Change').click())
  expect(asked.at(-1)).toBe('/api/workspace/schedules/files?folder=%2Fm%2FStick%2FNotes&schedule=x') // where its own stick is now
  await act(async () => within(card(), 'Choose another folder').click())
  await act(async () => within(card(), 'Use “Notes”').click())
  expect(asked.at(-1)).toBe('/api/workspace/schedules/files?folder=%2Fm%2FStick%2FNotes')
  await act(async () => within(card(), 'Save the changes').click())
  expect(sent[0].body).toMatchObject({ read: { folder: '/m/Stick/Notes' }, save: { folder: '/m/Stick/Out' }, picked: ['read'] })
})

it('changes the steps of a workflow with branches and says when its model is gone', async () => {
  const node = { id: 1, kind: 'infer', instruction: 'one', parents: [], condition: '', invert: false, repeat: 1, retries: 0 }
  const sent = server([{ ...row, steps: [], graph: [node], model: 'gone', minutes: null, once: '2020-01-01T10:00', enabled: false }])
  await open()
  const card = () => host.querySelector('article')!
  await act(async () => within(card(), 'Change').click())
  expect(card().textContent).toContain('The model of this schedule is gone')
  await type(card().querySelector<HTMLTextAreaElement>('.flow-node textarea')!, 'two')
  // its time is over, and a change of the text does not need another one
  await act(async () => within(card(), 'Save the changes').click())
  expect(sent[0].body).toMatchObject({ steps: [], graph: [{ ...node, instruction: 'two' }], once: '2020-01-01T10:00' })
  expect(sent[0].body).not.toHaveProperty('model')
})

it('plans with the model of the settings and says how many new files still wait', async () => {
  const sent = server([{ ...row, minutes: null, watch: { folder: '/h/In', types: ['pdf'] }, looked: 5, files_waiting: 3 }])
  await render({ model: 'fast' })
  expect(host.querySelector('article')!.textContent).toContain('3 more new files are waiting')
  await call('News')
  await act(async () => inside('Schedule it').click())
  expect(sent[0].body.model).toBe('fast')
})

it('keeps what was entered when the schedule is removed elsewhere, and makes a new one of it', async () => {
  let rows: object[] = [row]
  const sent = server([])
  const post = globalThis.fetch
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    await post(url, init)
    if (init?.method === 'PUT') return Response.json({ detail: 'Workflow not found.' }, { status: 404 })
    if (init?.method === 'POST') rows = [{ ...row, id: 'new', text: 'long' }]
    return Response.json(rows)
  })
  await open()
  const card = () => host.querySelector('article')!
  await act(async () => within(card(), 'Change').click())
  await type(card().querySelector('textarea')!, 'long')
  rows = []
  await act(async () => within(card(), 'Save the changes').click())
  expect(card().querySelector('textarea')!.value).toBe('long')
  expect(Array.from(card().querySelectorAll('[role=alert]'), e => e.textContent)).toEqual([expect.stringContaining('This schedule is not there any more')])
  await act(async () => within(card(), 'Save as a new schedule').click())
  expect(sent.map(call => [call.method, call.url, call.body.text])).toEqual([['PUT', '/api/workspace/schedules/x', 'long'], ['POST', '/api/workspace/schedules', 'long']])
  expect(Array.from(host.querySelectorAll('article'), e => e.id)).toEqual(['schedule-new'])
})

it('asks nothing when only the model is gone and nothing was changed', async () => {
  const sent = server([{ ...row, model: 'gone' }])
  await open()
  const card = () => host.querySelector('article')!
  const confirm = vi.fn(() => false)
  vi.stubGlobal('confirm', confirm)
  await act(async () => within(card(), 'Change').click())
  await act(async () => within(card(), 'Cancel').click())
  expect(confirm).not.toHaveBeenCalled()
  // saving without another change still takes the model out
  await act(async () => within(card(), 'Change').click())
  await act(async () => within(card(), 'Save the changes').click())
  expect(sent[0].body).not.toHaveProperty('model')
})

it('says that a schedule leaves out what it saves in the folder it reads', async () => {
  server([{ ...row, text: '', read: { folder: '/h/Notes' }, save: { folder: '/h/Notes', format: 'md' } }, { ...row, id: 'y', text: '', read: { folder: '/h/Notes' }, save: { folder: '/h/Out', format: 'md' } }])
  await open()
  for (const article of host.querySelectorAll('article')) await act(async () => within(article, 'Change').click())
  expect(Array.from(host.querySelectorAll('article'), e => e.textContent!.includes('What this schedule itself saves in the folder is left out'))).toEqual([true, false])
})
