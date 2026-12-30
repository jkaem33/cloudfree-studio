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
  changes: [], report: '', check: null, reason: null, skipped: [{ path: '.env', why: 'hidden' }], waiting_wishes: 0, steps: [step(1)], stream: 's1', seq: 3,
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
