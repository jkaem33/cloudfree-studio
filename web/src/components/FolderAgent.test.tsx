// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AGENT_EVENT, openAgent, type AgentRun, type AgentStep } from '../api/agent'
import { runMarkdown } from '../lib/agentLog'
import { FolderAgent, useAgentNotices, wantAgent } from './FolderAgent'
import { ToastProvider } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const step = (n: number, more: Partial<AgentStep> = {}): AgentStep =>
  ({ n, phase: 'work', tool: 'read', target: 'a.txt', ok: true, note: 'Lines 1 to 3 of 3', result: 'one', seconds: 1.2, tokens: 12, at: '2026-12-30T10:00:00Z', ...more })
const base: AgentRun = {
  id: 'r1', created: '2026-12-30T10:00:00Z', ended: null, goal: 'Tidy up', status: 'working', rights: 'ask', folder: '/home/me/Work', folder_shown: '~/Work', folder_name: 'Work',
  active: true, steps_n: 1, plan_first: true, rounds_max: 3, round: 1, plan: '1. Read', tasks: [{ title: 'Read', state: 'doing' }], tokens: 12, read_tokens: 40,
  changes: [], report: '', check: null, reason: null, skipped: [{ path: '.env', why: 'hidden' }], skipped_more: 0, files: null, opened: 0, readable: 0, waiting_wishes: 0, steps: [step(1)], stream: 's1', seq: 3,
}
const change = { id: 1, rev: 2, kind: 'edit' as const, source: 'a.txt', target: 'a.txt', state: 'proposed' as const, added: 1, removed: 1, binary: false, error: null }

let host: HTMLElement
let root: Root
let run: AgentRun
let events: ReadableStreamDefaultController<Uint8Array> | undefined
let calls: { method: string; path: string; body?: unknown }[]
let answers: Record<string, () => Response>

beforeEach(() => {
  run = base
  calls = []
  events = undefined
  localStorage.clear()
  answers = {
    'GET /api/agent': () => Response.json({ runs: [{ ...run, open: run.changes.length, reached: run.check?.reached ?? null }], rounds_max: 6, steps_max: 60, kept: 20 }),
    'GET /api/agent/states': () => Response.json({ states: [] }),
    'GET /api/agent/runs/r1': () => Response.json(run),
    'GET /api/agent/runs/r1/events': () => new Response(new ReadableStream({ start(c) { events = c } })),
    'GET /api/agent/runs/r1/changes/1': () => Response.json({ id: 1, rev: run.changes[0].rev, before: 'one\ntwo\n', after: 'one\nTWO\n' }),
  }
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  Element.prototype.scrollIntoView = () => {}
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const path = url.split('?')[0], method = init.method ?? 'GET'
    calls.push({ method, path: url, ...(init.body ? { body: JSON.parse(String(init.body)) } : {}) })
    return (answers[`${method} ${path}`] ?? (() => Response.json({ detail: `nothing for ${method} ${path}` }, { status: 404 })))()
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals() })

const settle = () => act(async () => { await new Promise(r => setTimeout(r, 20)) })
const button = (text: string) => [...host.querySelectorAll('button')].find(b => b.textContent!.trim() === text)!
const click = async (text: string) => { await act(async () => button(text).click()); await settle() }
async function show(props: Partial<React.ComponentProps<typeof FolderAgent>> = {}) {
  await act(async () => root.render(<FolderAgent enterprise={false} blocked={null} {...props} />))
  await settle()
}
const tell = (n: number, event: string, data: unknown) => act(async () => {
  events!.enqueue(new TextEncoder().encode(`id: s1-${n}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`))
  await new Promise(r => setTimeout(r, 10))
})
const posted = (path: string) => calls.filter(c => c.method === 'POST' && c.path === path).map(c => c.body)

it('shows a run at work after a reload and goes on with its events from where it was', async () => {
  await show()
  expect(host.textContent).toContain('Tidy up')
  expect(host.textContent).toContain('Ask me first')
  expect(calls.some(c => c.path === '/api/agent/runs/r1/events?stream=s1&after=3')).toBe(true)
  await tell(4, 'step', step(2, { tool: 'edit', note: 'Proposed' }))
  const { steps, stream, seq, ...head } = run
  void steps; void stream; void seq
  await tell(5, 'state', { ...head, tasks: [{ title: 'Read', state: 'done' }], changes: [change], steps_n: 2 })
  expect(host.querySelector('.agent-tasks')!.textContent).toContain('Done')
  expect(host.querySelectorAll('.agent-log ol > li')).toHaveLength(2)
  await tell(6, 'live', { phase: 'writing', tokens: 20, tool: 'read', target: 'b.txt' })
  expect(host.querySelector('.agent-run__live')!.textContent).toContain('Read b.txt')
})

it('reads the run again when its stream ends', async () => {
  await show()
  run = { ...base, active: false, stream: null, status: 'done', check: { reached: false, reason: 'One file is missing.', round: 3 } }
  await act(async () => { events!.close(); await new Promise(r => setTimeout(r, 30)) })
  expect(host.querySelector('.agent-run__status')!.textContent).toContain('Goal not reached')
  expect(host.textContent).toContain('One file is missing.')
})

it('decides about exactly the version on the screen', async () => {
  run = { ...base, active: false, stream: null, status: 'done', changes: [change] }
  answers['POST /api/agent/runs/r1/decide'] = () => Response.json(run = { ...run, changes: [{ ...change, state: 'accepted' }] } as AgentRun)
  await show()
  expect(host.querySelector('.agent-change .diff')).not.toBeNull()
  await click('Accept this file')
  expect(posted('/api/agent/runs/r1/decide')).toEqual([{ accept: true, changes: [{ id: 1, rev: 2 }] }])
  expect(host.querySelector('.agent-change')!.textContent).toContain('Accepted')
})

it('says why a decision was refused and shows the state of now', async () => {
  run = { ...base, active: false, stream: null, status: 'done', changes: [change] }
  answers['POST /api/agent/runs/r1/decide'] = () => { run = { ...run, changes: [{ ...change, rev: 3 }] }; return Response.json({ detail: 'This proposal changed in the meantime.' }, { status: 409 }) }
  await show()
  await click('Accept this file')
  expect(host.querySelector('[role=alert]')!.textContent).toContain('changed in the meantime')
  await click('Accept this file')
  expect(posted('/api/agent/runs/r1/decide').at(-1)).toMatchObject({ changes: [{ rev: 3 }] })
})

it('accepts nothing whose text did not come, but rejects it', async () => {
  run = { ...base, active: false, stream: null, status: 'done', changes: [change] }
  const text = answers['GET /api/agent/runs/r1/changes/1']
  answers['GET /api/agent/runs/r1/changes/1'] = () => Response.json({ detail: 'Studio is busy.' }, { status: 503 })
  await show()
  expect(host.querySelector('[role=alert]')!.textContent).toContain('Studio is busy.')
  expect(button('Accept').disabled).toBe(true)
  expect(button('Reject').disabled).toBe(false)
  answers['GET /api/agent/runs/r1/changes/1'] = text
  await click('Try again')
  expect(host.querySelector('.agent-change [role=alert]')).toBeNull()
  expect(button('Accept this file').disabled).toBe(false)
})

it('a file without a text to show can still be accepted', async () => {
  run = { ...base, active: false, stream: null, status: 'done', changes: [{ ...change, kind: 'delete', binary: true, target: null }] }
  answers['GET /api/agent/runs/r1/changes/1'] = () => Response.json({ detail: 'Gone.' }, { status: 503 })
  await show()
  expect(button('Accept').disabled).toBe(false)
})

it('says when the agent changed a proposal the person already saw', async () => {
  run = { ...base, changes: [change] }
  await show()
  expect(host.querySelector('.agent-change__again')).toBeNull()
  let send = () => {}
  answers['GET /api/agent/runs/r1/changes/1'] = () => new Response(new ReadableStream({ start(c) {
    send = () => { c.enqueue(new TextEncoder().encode(JSON.stringify({ id: 1, rev: 3, before: 'one\ntwo\n', after: 'one\nother\n' }))); c.close() }
  } }), { headers: { 'Content-Type': 'application/json' } })
  const { steps, stream, seq, ...head } = run
  void steps; void stream; void seq
  await tell(4, 'state', { ...head, changes: [{ ...change, rev: 3 }] })
  // the new text is on its way: there is nothing to accept
  expect(button('Accept this file')).toBeUndefined()
  expect(button('Accept').disabled).toBe(true)
  await act(async () => { send(); await new Promise(r => setTimeout(r, 20)) })
  expect(host.querySelector('.agent-change__again')!.textContent).toContain('changed this proposal')
  expect(host.querySelector('.agent-change .diff')!.textContent).toContain('other')
  answers['POST /api/agent/runs/r1/decide'] = () => Response.json(run)
  await click('Accept this file')
  expect(posted('/api/agent/runs/r1/decide')).toEqual([{ accept: true, changes: [{ id: 1, rev: 3 }] }])
})

it('"Accept all" leaves out what the agent changed after the person looked at it', async () => {
  const three = [change, { ...change, id: 2, source: 'b.txt', target: 'b.txt' }, { ...change, id: 3, source: 'c.txt', target: 'c.txt' }]
  run = { ...base, changes: three }
  await show()
  expect(button('Accept all 3').disabled).toBe(false)
  const first = host.querySelector<HTMLDetailsElement>('.agent-change')!
  const toggle = (open: boolean) => act(async () => { first.open = open; first.dispatchEvent(new Event('toggle')); await new Promise(r => setTimeout(r, 20)) })
  await toggle(false)
  const { steps, stream, seq, ...head } = run
  void steps; void stream; void seq
  run = { ...run, changes: [{ ...change, rev: 3 }, ...three.slice(1)] }
  await tell(4, 'state', { ...head, changes: run.changes })
  expect(first.querySelector('summary')!.textContent).toContain('Changed again')
  expect(host.textContent).toContain('The agent changed 1 proposal after you looked at it.')
  answers['POST /api/agent/runs/r1/decide'] = () => Response.json(run)
  await click('Accept all 2')
  expect(posted('/api/agent/runs/r1/decide')).toEqual([{ accept: true, changes: [{ id: 2, rev: 2 }, { id: 3, rev: 2 }] }])
  // looked at again: it belongs to the others
  await toggle(true)
  expect(first.querySelector('.agent-change__again')).not.toBeNull()
  await click('Accept all 3')
  expect(posted('/api/agent/runs/r1/decide').at(-1)).toMatchObject({ changes: [{ id: 1, rev: 3 }, { id: 2 }, { id: 3 }] })
})

it('shows names with every sign they have', async () => {
  const name = 'photo\u202egnp.command'
  run = { ...base, active: false, stream: null, status: 'done', changes: [{ ...change, kind: 'rename', target: name }],
    skipped: [{ path: name, why: 'link' }], steps: [step(1, { target: name, note: name, result: name })] }
  await show()
  expect(host.querySelector('.agent-change__name')!.textContent).toBe('a.txt → photo\\u202egnp.command')
  expect(host.querySelector('.agent-change__body')!.textContent).toContain('New name: photo\\u202egnp.command')
  expect(host.innerHTML).not.toContain('\u202e')
  expect(runMarkdown({ ...run, steps: [step(1, { target: name, note: name, result: '' })] })).not.toContain('\u202e')
})

it('starts with the plan the person changed', async () => {
  run = { ...base, active: false, stream: null, status: 'plan', tasks: [] }
  answers['POST /api/agent/runs/r1/plan'] = () => Response.json(run = { ...run, status: 'done' })
  await show()
  const field = host.querySelector<HTMLTextAreaElement>('.agent-plan textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, '1. Only look')
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await click('Start with this plan')
  expect(posted('/api/agent/runs/r1/plan')).toEqual([{ action: 'start', text: '1. Only look' }])
})

it('asks first by default, and starts only with a folder and a goal', async () => {
  answers['GET /api/agent'] = () => Response.json({ runs: [], rounds_max: 6, steps_max: 60, kept: 20 })
  await show()
  expect(host.querySelector<HTMLInputElement>('.agent-rights input:checked')!.closest('label')!.textContent).toContain('Ask me first')
  expect(button('Start').disabled).toBe(true)
  await click('Explain the folder')
  // an idea that only reads also asks for no more than that
  expect(host.querySelector<HTMLInputElement>('.agent-rights input:checked')!.closest('label')!.textContent).toContain('Only read')
  expect(host.textContent).toContain('Choose a folder first.')
  expect(button('Start').disabled).toBe(true)
})

it('says before the start what it can do with the files in the folder', async () => {
  run = { ...base, active: false, stream: null, status: 'stopped' }
  answers['GET /api/agent/folder'] = () => Response.json({ change: 1, read: 3, none: 12, names: ['a.jpg', 'b.jpg', 'c.jpg', 'd.jpg'], more: false })
  await show()
  expect(calls.at(-1)!.path).toBe('/api/agent/folder?path=%2Fhome%2Fme%2FWork&run=r1')
  expect(host.querySelector('.agent-place [role=status]')!.textContent).toBe(
    'It can read and change 1 text file. It can only read 3 Word, Excel, PowerPoint, LibreOffice and PDF files. It cannot read 12 files, for example a.jpg, b.jpg, c.jpg.')
})

it('a new task says which run its folder comes from, unless the person chose one: on another stick it has the same path', async () => {
  run = { ...base, active: false, stream: null, status: 'stopped' }
  answers['GET /api/agent/folder'] = () => Response.json({ change: 1, read: 0, none: 0, names: [], more: false })
  answers['GET /api/wissen/durchsuchen'] = () => Response.json({ pfad: '/home/me/Work', name: 'Work', anzeige: '~/Work', eltern: null, ordner: [], mehr: 0, waehlbar: true })
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  await show()
  await click('Explain the folder')
  await click('Start')
  expect(posted('/api/agent/runs')).toMatchObject([{ folder: '/home/me/Work', run: 'r1' }])
  const looked = calls.filter(c => c.path.startsWith('/api/agent/folder')).length
  await click('Other folder')
  await click('Use “Work”')
  // counted again, although the path is the same
  expect(calls.filter(c => c.path.startsWith('/api/agent/folder')).map(c => c.path).slice(looked)).toEqual(['/api/agent/folder?path=%2Fhome%2Fme%2FWork'])
  await click('Start')
  expect(posted('/api/agent/runs').at(-1)).not.toHaveProperty('run')
})

it('says in the end how much it opened and what nobody could read', async () => {
  run = { ...base, active: false, stream: null, status: 'done', check: { reached: true, reason: '', round: 1 }, files: { change: 2, read: 3, none: 61, more: false }, opened: 2, readable: 4,
    skipped: [{ path: 'Scan.pdf', why: 'scan' }], skipped_more: 11 }
  await show()
  wantAgent('r1')
  await act(async () => openAgent('r1'))
  await settle()
  expect(host.textContent).toContain('The agent opened 2 of 4 files it can read.')
  expect(host.textContent).not.toContain('are counted')
  expect(host.textContent).toContain('12 files were not read')
  expect(host.querySelector('.agent-skipped')!.textContent).toBe('Scan.pdf: a scan, with only pictures of the pagesand 11 more files without text')
  expect(runMarkdown(run)).toContain('- and 11 more files without text')
})

it('says in the end that not every file of a very large folder is counted', async () => {
  run = { ...base, active: false, stream: null, status: 'done', files: { change: 20_000, read: 0, none: 0, more: true }, opened: 3, readable: 20_000 }
  await show()
  wantAgent('r1')
  await act(async () => openAgent('r1'))
  await settle()
  expect(host.textContent).toContain('files it can read. The folder is very large, only the first 20,000 files are counted.')
})

it('does not tick off a task nobody looked at', async () => {
  run = { ...base, active: false, stream: null, status: 'done', check: { reached: true, reason: '', round: 1 },
    tasks: [{ title: 'Read', state: 'done' }, { title: 'Remove the empty file', state: 'open', unsure: true }] }
  await show()
  wantAgent('r1')
  await act(async () => openAgent('r1'))
  await settle()
  const [first, second] = host.querySelectorAll('.agent-tasks li')
  expect([first.textContent, second.textContent]).toEqual(['Read Done', 'Remove the empty file Not checked separately'])
  expect(host.textContent).toContain('did not check for each task')
})

it('asks for nothing in Enterprise and says why', async () => {
  await show({ enterprise: true })
  expect(host.textContent).toContain('Not available in Enterprise')
  expect(calls).toEqual([])
})

it('opens a run from a notice, unless it is already in sight', async () => {
  run = { ...base, active: false, stream: null, status: 'done' }
  function Page() { useAgentNotices(); return null }
  await act(async () => root.render(<ToastProvider><Page /></ToastProvider>))
  const opened = vi.fn()
  window.addEventListener('studio:agent', opened, { once: true })
  const event = (detail: object) => act(async () => { window.dispatchEvent(new CustomEvent(AGENT_EVENT, { detail })) })
  await event({ id: 'r1', status: 'done', ended: false }) // a decision, not the end
  await event({ id: 'r1', status: 'stopped', ended: true }) // the person did that
  expect(document.body.textContent).not.toContain('The agent is done.')
  await event({ id: 'r1', status: 'done', ended: true })
  expect(document.body.textContent).toContain('The agent is done.')
  await act(async () => [...document.querySelectorAll('button')].find(b => b.textContent === 'Show')!.click())
  expect(opened).toHaveBeenCalledOnce()
})

it('shows the wanted run when the workspace opens for it', async () => {
  run = { ...base, active: false, stream: null, status: 'done', report: 'All good.' }
  await show()
  expect(host.querySelector('.agent-run')).toBeNull() // nothing waits: the form is there
  await act(async () => { wantAgent('r1'); openAgent('r1') })
  await settle()
  expect(host.querySelector('.agent-report')!.textContent).toContain('All good.')
})

it('writes the whole run as Markdown', () => {
  const text = runMarkdown({ ...base, changes: [change], report: 'Done.', check: { reached: true, reason: 'Fine.', round: 1 }, steps: [step(1, { result: '```\ncode' })] })
  expect(text).toContain('# Agent run in Work')
  expect(text).toContain('- Changed: a.txt (+1 −1, Waits for you)')
  expect(text).toContain('- .env: hidden')
  expect(text).toContain('````\n```\ncode\n````')
})
