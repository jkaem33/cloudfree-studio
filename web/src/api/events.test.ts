import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { openEvents } from './events'

/* Several windows of one browser: each openEvents() is one. Locks, channel and connection are fakes. */
class Source {
  static all: Source[] = []
  onopen = () => {}
  onerror = () => {}
  closed = false
  names = new Map<string, (e: { data: string }) => void>()
  constructor() { Source.all.push(this) }
  addEventListener(name: string, listener: (e: { data: string }) => void) { this.names.set(name, listener) }
  close() { this.closed = true }
  send(name: string, data: string) { this.names.get(name)?.({ data }) }
}
class Channel {
  static all = new Set<Channel>()
  onmessage?: (e: { data: unknown }) => void
  constructor() { Channel.all.add(this) }
  postMessage(data: unknown) { for (const c of Channel.all) if (c !== this) queueMicrotask(() => { if (Channel.all.has(c)) c.onmessage?.({ data }) }) }
  close() { Channel.all.delete(this) }
}
type Held = { reject: (e: Error) => void }
let held: Held | undefined
let queue: (() => void)[]
const locks = {
  request(_: string, { steal, signal }: { steal?: boolean; signal?: AbortSignal }, work: () => Promise<void> | undefined) {
    return new Promise<void>((resolve, reject) => {
      const take = () => {
        const mine: Held = { reject }
        held = mine
        void Promise.resolve(work()).then(() => { if (held === mine) { held = undefined; queue.shift()?.() } resolve() })
      }
      signal?.addEventListener('abort', () => { queue = queue.filter((q) => q !== take); if (held?.reject !== reject) reject(Error('AbortError')) })
      if (steal) { held?.reject(Error('AbortError')); take() }
      else if (held) queue.push(take)
      else { // a browser never calls back at once
        const mine: Held = { reject }
        held = mine
        queueMicrotask(() => { if (held === mine) take() })
      }
    })
  },
}
const live = () => Source.all.filter((s) => !s.closed)
const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve() }
let windows: ReturnType<typeof openEvents>[]
function open() {
  const log: string[] = []
  const events = openEvents()
  events.onopen = () => log.push('open')
  events.onerror = () => log.push('error')
  events.addEventListener('chat', (e) => log.push(e.data))
  windows.push(events)
  return { events, log }
}
beforeEach(() => {
  vi.useFakeTimers()
  Source.all = []
  Channel.all.clear()
  held = undefined
  queue = []
  windows = []
  vi.stubGlobal('EventSource', Source)
  vi.stubGlobal('BroadcastChannel', Channel)
  vi.stubGlobal('navigator', { locks })
  vi.stubGlobal('document', { visibilityState: 'visible' })
})
afterEach(async () => {
  windows.forEach((w) => w.close())
  await settle()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('needs one connection for seven windows, and all of them hear everything', async () => {
  const all = Array.from({ length: 7 }, open)
  await settle()
  expect(live()).toHaveLength(1)
  live()[0].onopen()
  live()[0].send('chat', 'a')
  await settle()
  for (const { log } of all) expect(log).toEqual(['open', 'a'])
  // opened later: it asks whether there is a connection
  const late = open()
  await settle()
  expect(late.log).toEqual(['open'])
  live()[0].onerror()
  live()[0].onopen()
  await settle()
  for (const { log } of [...all, late]) expect(log.slice(-2)).toEqual(['error', 'open'])
})

it('goes on in the next window when the first one is closed', async () => {
  const [first, second, third] = [open(), open(), open()]
  await settle()
  live()[0].onopen()
  await settle()
  first.events.close()
  await settle()
  expect([Source.all.length, live().length]).toEqual([2, 1])
  live()[0].onopen() // tells both that something may be missing
  live()[0].send('chat', 'b')
  await settle()
  expect([second.log, third.log]).toEqual([['open', 'open', 'b'], ['open', 'open', 'b']])
  second.events.close()
  third.events.close()
  await settle()
  expect(live()).toHaveLength(0)
})

it('takes over from a window that went silent, but not from a slow one', async () => {
  const [first, second] = [open(), open()]
  await settle()
  live()[0].onopen()
  await vi.advanceTimersByTimeAsync(600_000)
  expect(Source.all).toHaveLength(1)
  const asleep = [...Channel.all][0]
  const post = asleep.postMessage
  asleep.postMessage = () => {}
  await vi.advanceTimersByTimeAsync(200_000)
  asleep.postMessage = post
  expect([Source.all.length, live().length]).toEqual([2, 1])
  live()[0].send('chat', 'c')
  await settle()
  expect([first.log.at(-1), second.log.at(-1)]).toEqual(['c', 'c'])
})

it('does not ask without a pause when the page is being left', async () => {
  let asked = 0
  const request = () => (++asked > 50 ? new Promise(() => {}) : Promise.reject(Error('InvalidStateError')))
  vi.stubGlobal('navigator', { locks: { request } })
  open()
  for (let i = 0; i < 300; i++) await Promise.resolve()
  expect(asked).toBe(1)
  await vi.advanceTimersByTimeAsync(1000)
  expect(asked).toBe(2)
})

it('works in a browser without locks', async () => {
  vi.stubGlobal('navigator', {})
  const [a, b] = [open(), open()]
  await settle()
  expect(live()).toHaveLength(2)
  live().forEach((s) => s.send('chat', 'x'))
  expect([a.log, b.log]).toEqual([['x'], ['x']])
})
