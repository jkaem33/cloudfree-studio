// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Status } from '../api/types'
import { IdleLock } from './IdleLock'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const state = { mode: 'enterprise', switchable: true, by_page: true, pinned: false, profile: 'enterprise', downloads: [],
  sample: null, violations: 0, idle: 5, backup: false, retention: 0, tools: [] } as NonNullable<Status['protection']>
const fetchMock = vi.fn()
let host: HTMLElement
let root: ReturnType<typeof createRoot>

beforeEach(() => {
  vi.useFakeTimers()
  fetchMock.mockReset().mockImplementation(async () => new Response('{"action":"lock"}', { status: 202 }))
  vi.stubGlobal('fetch', fetchMock)
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
const show = (value: Status['protection']) => act(() => root.render(<IdleLock state={value} />))
const pass = (seconds: number) => act(async () => { await vi.advanceTimersByTimeAsync(seconds * 1000) })
const dialog = () => host.querySelector('dialog')
const press = (index: number) => act(() => host.querySelectorAll<HTMLButtonElement>('dialog button')[index].click())

it('warns for a minute and then locks once', async () => {
  show(state)
  await pass(239)
  expect(dialog()!.open).toBe(false)
  await pass(1)
  expect(dialog()!.open).toBe(true)
  expect(dialog()!.textContent).toContain('60')
  await pass(59)
  expect(fetchMock).not.toHaveBeenCalled()
  await pass(5)
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(fetchMock.mock.calls[0][0]).toBe('/api/app/mode')
  expect(fetchMock.mock.calls[0][1].body).toBe('{"action":"lock"}')
})

it('stays unlocked on request and locks at once on request', async () => {
  show(state)
  await pass(250)
  press(0)
  expect(dialog()!.open).toBe(false)
  await pass(200)
  expect(fetchMock).not.toHaveBeenCalled()
  await pass(50)
  press(1)
  expect(fetchMock).toHaveBeenCalledTimes(1)
})

it('counts by the clock after sleep and tries again after an error', async () => {
  fetchMock.mockImplementationOnce(async () => { throw new TypeError('gone') })
  show(state)
  vi.setSystemTime(Date.now() + 3_600_000)
  await pass(1)
  expect(fetchMock).toHaveBeenCalledTimes(1)
  await pass(1)
  expect(fetchMock).toHaveBeenCalledTimes(2)
})

it('is not there on a Mac, in the other modes or without a time', () => {
  for (const other of [undefined, { ...state, by_page: false }, { ...state, mode: 'offline' as const }, { ...state, idle: null }]) {
    show(other)
    expect(dialog()).toBeNull()
  }
})
