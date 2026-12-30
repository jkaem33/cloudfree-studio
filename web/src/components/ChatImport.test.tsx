// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ChatImportJob, ImportChat } from '../api/share'
import { importOpen } from '../lib/chatImport'
import { ChatImport } from './ChatImport'
import { ToastProvider } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const chat = (key: string, title: string, status: ImportChat['status'] = 'new'): ImportChat =>
  ({ key, source: 'chatgpt', title, created_at: '2024-01-02T10:00:00Z', updated_at: `2024-0${key}-02T10:00:00Z`, messages: 4, attachments: key === '1' ? 2 : 0, status })
const JOB: ChatImportJob = { id: 'j1', name: 'export.zip', state: 'reading', progress: 0.5, error: null, result: null }
const READY: ChatImportJob = {
  ...JOB, state: 'ready', progress: 1,
  chats: [chat('3', 'Trip'), chat('2', 'Soup', 'here'), chat('1', '', 'deleted')],
  skipped: [{ reason: 'empty', count: 2, titles: ['Blank', 'Void'] }],
  others: 1, other_names: ['user.json'],
}

let host: HTMLElement
let root: Root
let calls: string[]
let answer: Record<string, () => Response>
const opened = vi.fn()

const settle = (ms = 5) => act(async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, ms)) })
const button = (name: string) => [...host.querySelectorAll<HTMLButtonElement>('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent) === name)
const click = async (name: string) => {
  const b = button(name)
  if (!b) throw Error(`no button ${name}`)
  act(() => b.click())
  await settle()
}
const pick = async (name = 'export.zip') => {
  const input = host.querySelector<HTMLInputElement>('input[type=file]')!
  Object.defineProperty(input, 'files', { configurable: true, value: [new File(['x'], name)] })
  act(() => { input.dispatchEvent(new Event('change', { bubbles: true })) })
  await settle()
}
const boxes = () => [...host.querySelectorAll<HTMLInputElement>('.ci-row input')]

beforeEach(async () => {
  opened.mockClear()
  calls = []
  answer = {
    'POST /api/chat-import?name=export.zip': () => Response.json(JOB),
    'GET /api/chat-import/j1': () => Response.json(READY),
    'POST /api/chat-import/j1': () => Response.json({ ...READY, state: 'done', chats: undefined, result: { imported: 1, updated: 0, left: 0, failed: 0, first: 'c9' } }),
    'DELETE /api/chat-import/j1': () => new Response(null, { status: 204 }),
  }
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
    const call = `${init.method ?? 'GET'} ${path}`
    calls.push(typeof init.body === 'string' ? `${call} ${init.body}` : call)
    return answer[call]()
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  act(() => root.render(<ToastProvider><ChatImport onOpenChat={opened} /></ToastProvider>))
  act(() => importOpen.set(true))
  await settle()
})
afterEach(() => {
  act(() => importOpen.set(false))
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('reads the file, shows what is in it, and takes over only what is chosen', async () => {
  await pick()
  expect(host.querySelector('[role=status]')!.textContent).toContain('Reading export.zip')
  await settle(60)
  expect(host.querySelector('.ci-found')!.textContent).toBe('3 chats, from Jan 2, 2024 to Mar 2, 2024')
  // here already: not to be chosen. Deleted on purpose: only by hand.
  expect(boxes().map((b) => [b.checked, b.disabled])).toEqual([[true, false], [false, true], [false, false]])
  expect(host.querySelector('.ci-list')!.textContent).toContain('Chat without a title')
  expect(host.querySelector('.ci-list')!.textContent).toContain('2 attachments, only their names')
  expect(host.querySelector('.ci-left')!.textContent).toBe('2 chats cannot be taken over2 without any text (for example Blank, Void)')
  expect(host.textContent).toContain('1 other file in the archive is not a chat (user.json).')

  await click('Bring in 1 chat')
  expect(calls.at(-1)).toBe('POST /api/chat-import/j1 {"keys":["3"]}')
  expect(host.querySelector('.ci-done')!.textContent).toContain('1 chat was taken over.')
  await click('Open the newest one')
  expect(opened).toHaveBeenCalledWith('c9')
  expect(importOpen.get()).toBe(false)
})

it('chooses all and none, and nothing without a chat', async () => {
  answer['POST /api/chat-import?name=export.zip'] = () => Response.json(READY)
  await pick()
  await click('Choose all')
  expect(boxes().map((b) => b.checked)).toEqual([true, false, true])
  await click('Choose none')
  expect(boxes().some((b) => b.checked)).toBe(false)
  expect(button('Bring in')!.disabled).toBe(true)
})

it('says that everything is here already', async () => {
  answer['POST /api/chat-import?name=export.zip'] = () => Response.json({ ...READY, chats: [chat('1', 'Trip', 'here'), chat('2', 'Soup', 'changed')] })
  await pick()
  expect(host.textContent).toContain('All chats of this file are already here.')
  expect(boxes().every((b) => b.disabled)).toBe(true)
})

it('names the reason when a file cannot be read, and takes another one', async () => {
  answer['POST /api/chat-import?name=export.zip'] = () => Response.json({ detail: 'This is no export.' }, { status: 422 })
  await pick()
  expect(host.querySelector('[role=alert]')!.textContent).toContain('This is no export.')
  answer['POST /api/chat-import?name=export.zip'] = () => Response.json({ ...JOB, state: 'failed', error: 'The file is damaged.' })
  await pick()
  expect(host.querySelector('[role=alert]')!.textContent).toContain('The file is damaged.')
  expect(host.querySelector('input[type=file]')).not.toBeNull()
})

it('forgets the file when it is closed before anything was taken over', async () => {
  answer['POST /api/chat-import?name=export.zip'] = () => Response.json(READY)
  await pick()
  await click('Close')
  expect(calls.at(-1)).toBe('DELETE /api/chat-import/j1')
  expect(calls.some((c) => c.startsWith('POST /api/chat-import/j1'))).toBe(false)
})

it('says where the earlier state of a chat is', async () => {
  const result = { imported: 0, updated: 3, replaced: 1, left: 0, failed: 0, first: 'c9' }
  answer['POST /api/chat-import?name=export.zip'] = () => Response.json(READY)
  answer['POST /api/chat-import/j1'] = () => Response.json({ ...READY, state: 'done', chats: undefined, result })
  await pick()
  await click('Bring in 1 chat')
  expect(host.querySelector('.ci-done')!.textContent).toContain('3 chats got their new messages.The earlier state of 1 of them is under “Deleted chats”')
})
