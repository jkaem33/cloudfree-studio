// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

type Values = Record<string, string | null>
type Persist = typeof import('./persist')

const tag = (value: string | null | undefined) => (value == null ? '' : `tag of ${value}`)
/**
 * The rules of workspace_state.py in small: only the named keys change, a foreign id is refused,
 * and so is a value made from an older one than the server has.
 */
function fakeServer(values: Values = {}, id = 'A') {
  const server = {
    id,
    values,
    puts: [] as Values[],
    down: false,
    answer: null as null | { status: number; body: object },
    fetch: vi.fn(async (_url: string, init?: RequestInit) => {
      if (server.down) throw new TypeError('no connection')
      if (server.answer) return new Response(JSON.stringify(server.answer.body), { status: server.answer.status })
      const tags = (all: Values) => Object.fromEntries(Object.entries(all).map(([key, value]) => [key, tag(value)]))
      if (init?.method !== 'PUT') return Response.json({ id: server.id, values: server.values, tags: tags(server.values) })
      const body = JSON.parse(init.body as string) as { id: string; values: Values; base?: Record<string, string> }
      if (body.id !== server.id) return new Response(JSON.stringify({ detail: 'x', code: 'replaced' }), { status: 409 })
      for (const [key, base] of Object.entries(body.base ?? {})) {
        const value = server.values[key] ?? null
        if (value !== body.values[key] && tag(value) !== base) {
          return Response.json({ detail: 'x', code: 'changed', value, tag: tag(value) }, { status: 409 })
        }
      }
      server.puts.push(body.values)
      Object.assign(server.values, body.values)
      return Response.json({ id: server.id, tags: tags(body.values) })
    }),
  }
  vi.stubGlobal('fetch', server.fetch)
  return server
}

const proto = Object.getPrototypeOf(localStorage) as Storage
const original = { getItem: proto.getItem, setItem: proto.setItem, removeItem: proto.removeItem }
/** A new page over the same browser store: modules start fresh, the patch of the last page is gone. */
async function page(): Promise<Persist> {
  Object.assign(proto, original)
  vi.resetModules()
  return import('./persist')
}

beforeEach(() => {
  vi.useFakeTimers()
  localStorage.clear()
})
afterEach(() => {
  Object.assign(proto, original)
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const FLOWS = 'studio.workflows'
const flow = (name: string, text = '') => ({ name, steps: [text] })

it('brings saved content into an empty browser before the app reads it', async () => {
  const server = fakeServer({ [FLOWS]: '[1]', 'studio.lang': 'de', 'studio.theme': null })
  await (await page()).hydrate()
  expect(localStorage.getItem(FLOWS)).toBe('[1]')
  expect(localStorage.getItem('studio.lang')).toBe('de')
  await vi.runAllTimersAsync()
  expect(server.puts).toEqual([])
})

it('uploads what only this browser has, once, and leaves out what belongs to this browser', async () => {
  localStorage.setItem(FLOWS, '[1]')
  localStorage.setItem('studio.tool.notes', '{"x":1}')
  localStorage.setItem('studio.chatTimings.v1', '[9]')
  const server = fakeServer()
  await (await page()).hydrate()
  await vi.runAllTimersAsync()
  expect(server.values).toEqual({ [FLOWS]: '[1]', 'studio.tool.notes': '{"x":1}' })
  server.puts.length = 0
  await (await page()).hydrate()
  await vi.runAllTimersAsync()
  expect(server.puts).toEqual([])
})

it('sends a change after a moment, one request for several, and a removed key as removed', async () => {
  const server = fakeServer({ 'studio.expert': '1' })
  await (await page()).hydrate()
  for (const text of ['a', 'ab', 'abc']) localStorage.setItem('studio.agentNotes', text)
  localStorage.removeItem('studio.expert')
  expect(server.puts).toEqual([])
  await vi.advanceTimersByTimeAsync(1500)
  expect(server.puts).toEqual([{ 'studio.agentNotes': 'abc' }, { 'studio.expert': null }])
  localStorage.setItem('studio.agentNotes', 'abc') // unchanged
  await vi.runAllTimersAsync()
  expect(server.puts).toHaveLength(2)
})

it('studioFlush sends right away and never fails', async () => {
  const server = fakeServer()
  await (await page()).hydrate()
  localStorage.setItem(FLOWS, '[2]')
  await window.studioFlush!()
  expect(server.values[FLOWS]).toBe('[2]')
  server.down = true
  localStorage.setItem(FLOWS, '[3]')
  await expect(window.studioFlush!()).resolves.toBeUndefined()
  server.down = false
  await vi.runAllTimersAsync()
  expect(server.values[FLOWS]).toBe('[3]')
})

it('a change that never reached the server wins at the next start', async () => {
  const server = fakeServer({ [FLOWS]: '[1]' })
  await (await page()).hydrate()
  server.down = true
  localStorage.setItem(FLOWS, '[1,2]')
  await window.studioFlush!()
  server.down = false
  server.values['studio.theme'] = 'dark' // changed elsewhere meanwhile
  await (await page()).hydrate()
  expect(localStorage.getItem(FLOWS)).toBe('[1,2]')
  expect(localStorage.getItem('studio.theme')).toBe('dark')
  await vi.runAllTimersAsync()
  expect(server.values[FLOWS]).toBe('[1,2]')
})

it('takes over what another window changed or removed, if nothing is waiting here', async () => {
  const server = fakeServer({ [FLOWS]: '[1]', 'studio.split': '1' })
  await (await page()).hydrate()
  server.values[FLOWS] = '[1,2]'
  server.values['studio.split'] = null
  await (await page()).hydrate()
  expect(localStorage.getItem(FLOWS)).toBe('[1,2]')
  expect(localStorage.getItem('studio.split')).toBeNull()
  await vi.runAllTimersAsync()
  expect(server.puts).toEqual([])
})

it('joins the lists of a browser and a server that never met and loses neither graph', async () => {
  localStorage.setItem(FLOWS, JSON.stringify([flow('A'), flow('B', 'mine')]))
  localStorage.setItem('studio.favorites', '["x","y"]')
  localStorage.setItem('studio.agentNotes', 'mine')
  localStorage.setItem('studio.theme', 'light')
  localStorage.setItem('studio.graph.v1', '[{"id":1}]')
  const server = fakeServer({
    [FLOWS]: JSON.stringify([flow('A'), flow('B', 'theirs')]), 'studio.favorites': '["y","z"]',
    'studio.agentNotes': 'theirs', 'studio.theme': 'dark', 'studio.graph.v1': '[{"id":2}]',
  })
  await (await page()).hydrate()
  await vi.runAllTimersAsync()
  expect(JSON.parse(server.values[FLOWS]!)).toEqual([flow('A'), flow('B', 'theirs'), flow('B (2)', 'mine')])
  expect(server.values['studio.favorites']).toBe('["y","z","x"]')
  expect(server.values['studio.agentNotes']).toBe('theirs\n\nmine')
  expect(localStorage.getItem('studio.theme')).toBe('dark')
  expect(localStorage.getItem('studio.graph.v1')).toBe('[{"id":2}]')
  expect(JSON.parse(server.values['studio.localTools.v1']!)).toEqual([{ name: 'Graph', nodes: [{ id: 1 }] }])
})

it('starts without the server, says when saved content came late, and sends nothing until then', async () => {
  const server = fakeServer({ [FLOWS]: '[1]' })
  server.down = true
  const persist = await page()
  await persist.hydrate()
  localStorage.setItem(FLOWS, '[]')
  await vi.advanceTimersByTimeAsync(1500)
  server.down = false
  await vi.advanceTimersByTimeAsync(6000)
  expect(persist.persistProblem()).toEqual({ kind: 'late' })
  expect(server.values[FLOWS]).toBe('[1]')
})

it('does not wait forever for a server that does not answer', async () => {
  vi.useRealTimers()
  vi.stubGlobal('fetch', (_url: string, init: RequestInit) =>
    new Promise((_, reject) => init.signal!.addEventListener('abort', () => reject(new Error('aborted')))))
  await expect((await page()).hydrate(20)).resolves.toBeUndefined()
})

it('after a restore the page stops writing and the restored content wins', async () => {
  const server = fakeServer({ [FLOWS]: '["new"]' })
  const persist = await page()
  await persist.hydrate()
  server.id = 'B'
  server.values = { [FLOWS]: '["old"]' }
  localStorage.setItem(FLOWS, '["newer"]')
  await persist.flush()
  expect(persist.persistProblem()).toEqual({ kind: 'replaced' })
  expect(server.values[FLOWS]).toBe('["old"]')
  await (await page()).hydrate()
  expect(localStorage.getItem(FLOWS)).toBe('["old"]')
})

it('tells when something is too large, and that it is saved again once it fits', async () => {
  const server = fakeServer()
  const persist = await page()
  await persist.hydrate()
  server.answer = { status: 413, body: { detail: 'Too large', code: 'too_large' } }
  localStorage.setItem(FLOWS, '[1]')
  await persist.flush()
  expect(persist.persistProblem()).toEqual({ kind: 'failed', detail: 'Too large' })
  // only in this browser: the Mac app has to ask before it quits or changes the mode
  const { anyUnsaved } = await import('./unsaved')
  expect(anyUnsaved()).toBe(true)
  server.answer = null
  localStorage.setItem(FLOWS, '[]')
  await persist.flush()
  expect(persist.persistProblem()).toBeNull()
  expect(anyUnsaved()).toBe(false)
})

it('names a full disk, and is quiet again once it was saved', async () => {
  const server = fakeServer()
  const persist = await page()
  await persist.hydrate()
  server.answer = { status: 507, body: { detail: 'Your disk is full.', code: 'disk_full' } }
  localStorage.setItem(FLOWS, '[1]')
  await persist.flush()
  expect(persist.persistProblem()).toEqual({ kind: 'full' })
  server.answer = null
  await persist.flush()
  expect(server.values[FLOWS]).toBe('[1]')
  expect(persist.persistProblem()).toBeNull()
})

it('keeps working in this browser where the server does not store it', async () => {
  const server = fakeServer()
  server.answer = { status: 403, body: { detail: 'off' } }
  const persist = await page()
  await persist.hydrate()
  localStorage.setItem(FLOWS, '[1]')
  await persist.flush()
  expect(server.fetch).toHaveBeenCalledTimes(1)
  expect(persist.persistProblem()).toBeNull()
})

it('sends what waits when the page goes away', async () => {
  const server = fakeServer()
  await (await page()).hydrate()
  localStorage.setItem(FLOWS, '[1]')
  window.dispatchEvent(new Event('pagehide'))
  expect(server.fetch.mock.lastCall![1]).toMatchObject({ method: 'PUT', keepalive: true })
})

const saved = (server: { values: Values }, key = FLOWS) => JSON.parse(server.values[key]!) as unknown
const store = (key: string, value: unknown) => localStorage.setItem(key, JSON.stringify(value))

it('a list saved in another browser meanwhile is joined, not overwritten, and the page says so', async () => {
  const [common, app, tab, more] = ['common', 'app', 'tab', 'more'].map((name) => flow(name))
  const server = fakeServer({ [FLOWS]: JSON.stringify([common]) })
  const persist = await page()
  await persist.hydrate()
  server.values[FLOWS] = JSON.stringify([common, app])
  store(FLOWS, [common, tab])
  await persist.flush()
  expect(saved(server)).toEqual([common, app, tab])
  expect(persist.persistProblem()).toEqual({ kind: 'joined' })
  // The page still shows its own list: what it does to that goes on into the joined one
  store(FLOWS, [tab, more])
  await persist.flush()
  expect(saved(server)).toEqual([app, tab, more])
  store(FLOWS, [flow('tab', 'edited'), more])
  await persist.flush()
  expect(saved(server)).toEqual([app, more, flow('tab', 'edited')])
  const reloaded = await page()
  await reloaded.hydrate()
  expect(JSON.parse(localStorage.getItem(FLOWS)!)).toEqual([app, more, flow('tab', 'edited')])
  await vi.runAllTimersAsync()
  expect(reloaded.persistProblem()).toBeNull()
})

it('an entry edited in both browsers is there twice', async () => {
  const server = fakeServer({ [FLOWS]: JSON.stringify([flow('A', '1')]), 'studio.facts.v1': '{"Name":"Ada","City":"Ulm"}' })
  const persist = await page()
  await persist.hydrate()
  server.values[FLOWS] = JSON.stringify([flow('A', 'app')])
  server.values['studio.facts.v1'] = '{"Name":"Bo","City":"Ulm"}'
  store(FLOWS, [flow('A', 'tab')])
  store('studio.facts.v1', { Name: 'Cy' })
  await persist.flush()
  expect(saved(server)).toEqual([flow('A', 'app'), flow('A (2)', 'tab')])
  expect(saved(server, 'studio.facts.v1')).toEqual({ Name: 'Bo', 'Name (2)': 'Cy' })
})

it('notes keep both texts once, also when the page goes on writing', async () => {
  const key = 'studio.agentNotes'
  const server = fakeServer({ [key]: 'old' })
  const persist = await page()
  await persist.hydrate()
  server.values[key] = 'from the app'
  for (const text of ['from the tab', 'from the tab, longer']) {
    localStorage.setItem(key, text)
    await persist.flush()
    expect(server.values[key]).toBe(`from the app\n\n${text}`)
  }
})

it.each([false, true])('an unsent list is joined at the next start (mark of an earlier build: %s)', async (earlier) => {
  const [common, gone, app, tab] = ['common', 'gone', 'app', 'tab'].map((name) => flow(name))
  const server = fakeServer({ [FLOWS]: JSON.stringify([common, gone]), 'studio.theme': 'dark' })
  await (await page()).hydrate()
  server.down = true
  store(FLOWS, [common, tab])
  localStorage.setItem('studio.theme', 'light')
  await window.studioFlush!()
  server.down = false
  server.values[FLOWS] = JSON.stringify([common, gone, app])
  server.values['studio.theme'] = 'system'
  if (earlier) localStorage.setItem(`studio.unsent:${FLOWS}`, '1')
  await (await page()).hydrate()
  // The earlier mark does not say what the list was before, so nothing can be known as removed
  const all = earlier ? [common, gone, app, tab] : [common, app, tab]
  expect(JSON.parse(localStorage.getItem(FLOWS)!)).toEqual(all)
  await vi.runAllTimersAsync()
  expect(saved(server)).toEqual(all)
  expect(server.values['studio.theme']).toBe('light') // a single choice: the last one wins
})

it('its own save is no conflict when the page comes back after it was left', async () => {
  const server = fakeServer({ [FLOWS]: JSON.stringify([flow('A', '1')]) })
  const persist = await page()
  await persist.hydrate()
  store(FLOWS, [flow('A', '2')])
  window.dispatchEvent(new Event('pagehide'))
  await vi.advanceTimersByTimeAsync(0)
  store(FLOWS, [flow('A', '3')])
  await persist.flush()
  expect(saved(server)).toEqual([flow('A', '3')])
  expect(persist.persistProblem()).toBeNull()
})

it('two tabs of one browser: a prompt removed from what the other tab stored stays removed', async () => {
  const key = 'studio.prompts'
  const server = fakeServer({ [key]: '["common"]' })
  const persist = await page()
  await persist.hydrate()
  // The other tab saved to the shared store and to the server
  original.setItem.call(localStorage, key, '["new","common"]')
  server.values[key] = '["new","common"]'
  expect(localStorage.getItem(key)).toBe('["new","common"]') // the component reads it again
  store(key, ['common'])
  await persist.flush()
  expect(saved(server, key)).toEqual(['common'])
  expect(persist.persistProblem()).toBeNull()
})

it('a tab that already shows what the other one added has nothing to tell', async () => {
  const [common, other, own] = ['common', 'other', 'own'].map((name) => flow(name))
  const server = fakeServer({ [FLOWS]: JSON.stringify([common]) })
  const persist = await page()
  await persist.hydrate()
  server.values[FLOWS] = JSON.stringify([common, other])
  store(FLOWS, [own, common, other])
  await persist.flush()
  expect(saved(server)).toEqual([own, common, other])
  expect(persist.persistProblem()).toBeNull()
})

it('what was changed before a slow server answered counts at the next start, removed entries too', async () => {
  const server = fakeServer({ [FLOWS]: JSON.stringify([flow('gone'), flow('A', 'one')]) })
  await (await page()).hydrate()
  server.down = true
  const persist = await page()
  await persist.hydrate()
  store(FLOWS, [flow('A', 'two')])
  server.down = false
  await vi.advanceTimersByTimeAsync(6000)
  expect(persist.persistProblem()).toBeNull() // only this page changed something: nothing to reload
  await (await page()).hydrate()
  await vi.runAllTimersAsync()
  expect(JSON.parse(localStorage.getItem(FLOWS)!)).toEqual([flow('A', 'two')])
  expect(saved(server)).toEqual([flow('A', 'two')])
})

/** Two pages over one store, like two tabs of a browser: `on` runs with the page's own watch in place. */
async function tab() {
  const persist = await page()
  await persist.hydrate()
  const own = { getItem: proto.getItem, setItem: proto.setItem, removeItem: proto.removeItem }
  return { persist, on: <T,>(run: () => T) => { Object.assign(proto, own); return run() } }
}

it('two tabs: a star removed where it was seen later stays removed', async () => {
  const key = 'studio.favorites'
  const server = fakeServer()
  const [a, b] = [await tab(), await tab()]
  a.on(() => store(key, ['x']))
  await a.persist.flush()
  expect(b.on(() => localStorage.getItem(key))).toBe('["x"]')
  b.on(() => store(key, []))
  await b.persist.flush()
  expect(saved(server, key)).toEqual([])
  expect(b.persist.persistProblem()).toBeNull()
})

it.each([false, true])('two tabs save while the server is away: nothing is lost (the later one sends first: %s)', async (later) => {
  const key = 'studio.prompts'
  const server = fakeServer({ [key]: '["c"]' })
  const [a, b] = [await tab(), await tab()]
  server.down = true
  a.on(() => store(key, ['P', 'c']))
  await a.persist.flush()
  b.on(() => { localStorage.getItem(key); store(key, ['Q', 'P', 'c']) })
  await b.persist.flush()
  server.down = false
  server.values[key] = '["E","c"]'
  for (const page of later ? [b, a] : [a, b]) await page.persist.flush()
  await vi.runAllTimersAsync()
  expect((saved(server, key) as string[]).sort()).toEqual(['E', 'P', 'Q', 'c'])
})

it('two tabs: a tab that did not read the other one\'s new entry does not remove it', async () => {
  const [common, other, own] = ['common', 'other', 'own'].map((name) => flow(name))
  const server = fakeServer({ [FLOWS]: JSON.stringify([common]) })
  const [a, b] = [await tab(), await tab()]
  a.on(() => store(FLOWS, [common, own]))
  b.on(() => store(FLOWS, [common, own, other])) // before the first tab has sent
  await a.persist.flush()
  a.on(() => store(FLOWS, [own]))
  await a.persist.flush()
  await b.persist.flush()
  expect((saved(server) as typeof common[]).map((v) => v.name).sort()).toEqual(['other', 'own'])
})

it('notes removed after a join are gone, the other text stays', async () => {
  const key = 'studio.agentNotes'
  const server = fakeServer({ [key]: 'old' })
  const persist = await page()
  await persist.hydrate()
  server.values[key] = 'from the app'
  localStorage.setItem(key, 'from the tab')
  await persist.flush()
  localStorage.removeItem(key)
  await persist.flush()
  expect(server.values[key]).toBe('from the app')
})

it('the prompt history is joined without a word: newest first, 50 at most', async () => {
  const key = 'studio.promptHistory.v1'
  const old = Array.from({ length: 50 }, (_, i) => `old ${i}`)
  const server = fakeServer({ [key]: JSON.stringify(old) })
  const persist = await page()
  await persist.hydrate()
  server.values[key] = JSON.stringify(['app', ...old.slice(0, 49)])
  store(key, ['mine', ...old.slice(0, 49)])
  await persist.flush()
  expect(saved(server, key)).toEqual(['mine', 'app', ...old.slice(0, 48)])
  expect(persist.persistProblem()).toBeNull()
})
