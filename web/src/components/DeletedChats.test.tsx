// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { DeletedChats } from './DeletedChats'
import { ToastProvider } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let list: Record<string, unknown>[]
let calls: string[]
let fail: string | null
let host: HTMLElement
let root: Root
const restored = vi.fn()

const settle = () => act(async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 5)) })
const click = async (name: string, inside: ParentNode = host) => {
  const b = [...inside.querySelectorAll<HTMLButtonElement>('button')].filter((x) => (x.getAttribute('aria-label') ?? x.textContent) === name).at(-1)
  if (!b) throw Error(`no button ${name}`)
  act(() => b.click())
  await settle()
}

beforeEach(async () => {
  restored.mockClear()
  calls = []
  fail = null
  list = [
    { key: 'k1', title: 'Lease', deleted_at: '2026-12-24T10:00:00Z', message_count: 2, readable: true },
    { key: 'k2', title: 'Recipe', deleted_at: '2026-12-20T10:00:00Z', message_count: 1, readable: true },
    { key: 'k3', title: 'k3.json', deleted_at: null, message_count: 0, readable: false },
  ]
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    calls.push(`${method} ${path}`)
    if (fail && method !== 'GET') return Response.json({ detail: fail }, { status: 500 })
    if (method === 'DELETE') {
      const key = path.split('/')[4]
      list = key ? list.filter((c) => c.key !== key) : []
      return Response.json({ deleted: 1 })
    }
    if (method === 'POST') return Response.json({ id: 'c1' })
    if (path.endsWith('/papierkorb')) return Response.json({ chats: list })
    return Response.json({ key: 'k1', title: 'Lease', deleted_at: null, messages: [{ id: 'q', role: 'user', content: 'How long?' }, { id: 'a', role: 'assistant', content: 'Three **months**.' }] })
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  act(() => root.render(<ToastProvider><DeletedChats open onClose={() => {}} onRestored={restored} /></ToastProvider>))
  await settle()
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

const rows = () => [...host.querySelectorAll('.cs-row')]

it('shows a deleted chat and brings it back', async () => {
  expect(rows().map((r) => r.querySelector('.cs-row__name, .dc-open')!.textContent)).toEqual(['Lease', 'Recipe', 'k3.json'])
  expect(rows()[2].textContent).not.toContain('Restore')
  await click('Lease')
  expect(host.querySelector('.dc-message strong')!.textContent).toBe('months')
  await click('Restore')
  expect(calls).toContain('POST /api/chats/papierkorb/k1/wiederherstellen')
  expect(restored).toHaveBeenCalledWith('c1')
})

it('deletes for good only after a question', async () => {
  await click('Delete “Recipe” for good', rows()[1])
  expect(calls.some((c) => c.startsWith('DELETE'))).toBe(false)
  await click('Delete for good')
  expect(calls).toContain('DELETE /api/chats/papierkorb/k2')
  expect(rows()).toHaveLength(2)
  await click('Delete all for good')
  await click('Delete for good')
  expect(calls).toContain('DELETE /api/chats/papierkorb')
  expect(rows()).toHaveLength(0)
})

it('says why something did not work', async () => {
  fail = 'The disk is full.'
  await click('Restore', rows()[0])
  expect(host.querySelector('[role=alert]')!.textContent).toContain('The disk is full.')
  expect(restored).not.toHaveBeenCalled()
})
