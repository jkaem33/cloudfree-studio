// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { usePreload } from './preload'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
type Message = Parameters<typeof usePreload>[0]
const EMPTY: Message = { draft: 'chat.new', chatId: null, text: '', pictures: 0, documents: 0, knowledge: false, blocked: false }
let host: HTMLElement
let root: Root
let typed: () => void
let message: Message
const call = vi.spyOn(api, 'preloadLlm')

function Field(props: Message) {
  typed = usePreload(props)
  return null
}
const show = (change: Partial<Message>) => act(() => root.render(<Field {...(message = { ...message, ...change })} />))
const type = (text: string) => { typed(); show({ text }) }
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

beforeEach(() => {
  vi.useFakeTimers()
  call.mockReset().mockResolvedValue({ state: 'started', reason: null })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  message = EMPTY
  show({})
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
})

it('asks once, 300 ms after the first characters', async () => {
  type('H')
  await wait(200)
  type('He')
  expect(call).not.toHaveBeenCalled()
  await wait(100)
  expect(call.mock.calls).toEqual([[null, false, false]])
  for (const text of ['Hel', 'Hell', 'Hello']) { type(text); await wait(1000) }
  expect(call).toHaveBeenCalledTimes(1)
})

it('asks again after 2 minutes of typing, not without typing', async () => {
  type('H')
  await wait(130_000)
  expect(call).toHaveBeenCalledTimes(1)
  type('He')
  await wait(300)
  expect(call).toHaveBeenCalledTimes(2)
})

it('asks again for another chat, and for a picture at once', async () => {
  type('H')
  await wait(300)
  show({ pictures: 1 })
  expect(call.mock.calls).toEqual([[null, false, false], [null, true, false]])
  show({ draft: 'chat.c2', chatId: 'c2', text: '', pictures: 0 })
  type('x')
  await wait(300)
  expect(call).toHaveBeenLastCalledWith('c2', false, false)
})

it('asks again for the next message, also in a second new chat', async () => {
  type('H')
  await wait(300)
  show({ text: '', blocked: true }) // sent
  show({ blocked: false })
  type('W')
  await wait(300)
  expect(call).toHaveBeenCalledTimes(2)
})

it('says that a search comes first, also when it is switched on or off', async () => {
  show({ knowledge: true })
  type('H')
  await wait(300)
  show({ knowledge: false })
  type('He')
  await wait(300)
  expect(call.mock.calls).toEqual([[null, false, true], [null, false, false]])
})

it('asks at once for a document, in text mode', () => {
  show({ documents: 1 })
  expect(call.mock.calls).toEqual([[null, false, false]])
})

it('stays quiet when a chat with an unsent message opens', async () => {
  show({ draft: 'chat.c1', chatId: 'c1', text: 'half a question', pictures: 1, documents: 2 })
  await wait(5000)
  expect(call).not.toHaveBeenCalled()
})

it.each([['sent', { text: '' }], ['another chat', { draft: 'chat.c2', chatId: 'c2', text: 'old' }], ['an answer runs', { blocked: true }]])(
  'drops the timer: %s', async (_, change) => {
    type('Hi')
    await wait(100)
    show(change)
    await wait(1000)
    expect(call).not.toHaveBeenCalled()
  })

it('does not ask while offline or answering', async () => {
  show({ blocked: true })
  type('Hi')
  show({ pictures: 1 })
  await wait(1000)
  expect(call).not.toHaveBeenCalled()
})

it('says nothing when the server does not know the request', async () => {
  call.mockRejectedValue(new Error('404'))
  type('Hi')
  await wait(300)
  expect(call).toHaveBeenCalledTimes(1)
  expect(host.textContent).toBe('')
})
