/**
 * Keeps the saved content of the workspace on the server (`/api/workspace/state`), so that it
 * survives a cleared browser store, a quit of the Mac app and a move to another computer.
 *
 * localStorage stays what the components read and write, synchronously and under its old keys.
 * This module watches it in one place (Storage.prototype) instead of at every call, so a new
 * `localStorage.setItem` is saved as soon as its key is in MIRRORED.
 *
 * - `hydrate()` runs before the first render and brings the server's values into localStorage.
 *   Nothing is sent before that worked, so an empty browser store never replaces saved content.
 * - Every change leaves a mark (`studio.unsent:<key>`) until the server has it. A marked value
 *   wins at the next start: it is newer than what the server knows.
 * - Lists (LISTS) can change in two browsers at the same time, for example in the Mac app and in
 *   a tab. What this page added, edited or removed then goes into the server's list, instead of
 *   its whole list over the other one. For everything else the last one wins.
 * - Without an answer the page starts with what this browser has.
 *
 * No import of the i18n code here: it reads the language from localStorage when it loads, and
 * that must happen after `hydrate()` (see main.tsx).
 */

import { markUnsaved } from './unsaved'

const ENDPOINT = '/api/workspace/state'
/** Id of the server's content this browser store is in step with (missing: never was). */
const SYNC_KEY = 'studio.sync.v1'
const MARK = 'studio.unsent:'
const START_TIMEOUT = 2500
const SEND_DELAY = 1200
/** Browsers accept at most 64 KB in requests that outlive the page. */
const KEEPALIVE_BYTES = 60_000

const FLOWS = 'studio.workflows'
const GRAPH = 'studio.graph.v1'
const TOOLS = 'studio.localTools.v1'
const COLLECTIONS = 'studio.knowledge.collections'
const LAYOUTS = 'studio.layouts'
const PROMPTS = 'studio.prompts'
const PROMPT_NAMES = 'studio.promptNames'
const FAVORITES = 'studio.favorites'
const HISTORY = 'studio.promptHistory.v1'
const FACTS = 'studio.facts.v1'
const NOTES = 'studio.agentNotes'
const LEARN = 'studio.learn.v1'
const COMPOSITION = 'studio.composition.v1'

/** What can be joined: lists of things with a name or of plain texts, the facts and the notes. */
const LISTS = new Set([FLOWS, TOOLS, COLLECTIONS, LAYOUTS, PROMPTS, PROMPT_NAMES, FAVORITES, HISTORY, FACTS, NOTES, LEARN])
/** The newest entry comes first, and the oldest ones fall out at the limit. */
const NEWEST_FIRST = new Set([HISTORY, PROMPTS, PROMPT_NAMES, LEARN])
/** ImageMode.tsx and Controls.tsx keep this many. */
const HISTORY_LENGTH = 50

/**
 * Everything a person made or set. Not here on purpose, because it only means something in this
 * browser: the open chat, notifications, measured times, dismissed hints.
 */
const MIRRORED = new Set([
  FLOWS, GRAPH, TOOLS, COLLECTIONS, LAYOUTS, PROMPTS, PROMPT_NAMES, FAVORITES, HISTORY, FACTS, NOTES, LEARN, COMPOSITION,
  'studio.flow.recovery.v1', 'studio.draft.v2', 'studio.imageProfile', 'studio.split', 'studio.expert', 'studio.dock', 'studio.wide',
  'studio.lang', 'studio.theme', 'studio.glass', 'studio.colors', 'studio.shortcuts.v1', 'studio.voice.v1', 'studio.tour.v1','studio.thinking.v1', 'studio.thinking.level.v1', 'studio.profile.v1', 'studio.wissen', 'studio.knowledge.folders', 'studio.projekt',
])

export function mirrored(key: string): boolean {
  // studio.text.: what a person typed and has not sent or saved yet (drafts.ts)
  return MIRRORED.has(key) || key.startsWith('studio.tool.') || key.startsWith('studio.text.')
}

type Content = { id: string; values: Record<string, string | null>; tags?: Record<string, string> }
/**
 * late: the server answered after the start; replaced: a restore took place; joined: the server
 * has more in a list than this page shows; failed: not saved
 */
export type PersistProblem = { kind: 'late' | 'replaced' | 'joined' | 'full' } | { kind: 'failed'; detail: string }

let store: Storage
let native: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>
let ready = false
let off = false
let timer: ReturnType<typeof setTimeout> | undefined
let sending: Promise<void> = Promise.resolve()
let failures = 0
const waiting = new Set<string>()
/** Too large for the server: sent again only after the person changed them. */
const refused = new Set<string>()
/** The server's value did not fit into this browser: never replace it with what the page has. */
const unread = new Set<string>()
/**
 * Per list: what this page had when the server last knew it, and what the server has (with its
 * tag). They differ after a join: the components still show the page's own list until a reload.
 */
type Known = { mine: string | null; theirs: string | null; tag: string }
const known = new Map<string, Known>()
const NOTHING: Known = { mine: null, theirs: null, tag: '' }
/**
 * Per list: what this page last read or wrote. The store is shared by all tabs of this browser, so
 * it can hold more than the page shows; a change can only remove what the page knew.
 */
const seen = new Map<string, string | null>()

let problem: PersistProblem | null = null
const listeners = new Set<() => void>()
export function persistProblem() {
  return problem
}
export function onPersistProblem(listener: () => void) {
  listeners.add(listener)
  return () => void listeners.delete(listener)
}
function report(next: PersistProblem | null) {
  if (problem?.kind === next?.kind && next?.kind !== 'failed') return
  problem = next
  listeners.forEach((l) => l())
}

const read = (key: string) => native.getItem.call(store, key)
function write(key: string, value: string | null) {
  if (value === null) native.removeItem.call(store, key)
  else native.setItem.call(store, key, value)
}
function mark(key: string) {
  waiting.add(key)
  try {
    if (!LISTS.has(key)) return write(MARK + key, '1')
    // What the list was before: the next start can tell then what was added and what was removed.
    // A mark that is there already, also one of another tab, says what the server knew last.
    const then = known.get(key) ?? NOTHING
    const base = markedBase(key)
    if (base === undefined) write(MARK + key, JSON.stringify(then.mine))
    else known.set(key, { ...then, mine: base })
  } catch {
    /* store full: the change is still sent, only a crash right now would lose it */
  }
}
/** What an unsent list was before its change; undefined without a mark or with one of an earlier build. */
function markedBase(key: string): string | null | undefined {
  const mark = read(MARK + key)
  return mark === null || mark === '1' ? undefined : (JSON.parse(mark) as string | null)
}
/** The page reads a list: what another tab stored and sent meanwhile is known to this page from now on. */
function noticed(key: string, value: string | null) {
  seen.set(key, value)
  const then = known.get(key) ?? (ready ? NOTHING : undefined)
  if (!then || then.mine === value || read(MARK + key) !== null) return
  known.set(key, { ...then, mine: value, theirs: then.mine === then.theirs ? value : then.theirs })
}
function changed(key: string, before: string | null) {
  if (off || !mirrored(key) || unread.has(key) || read(key) === before) return
  mark(key)
  schedule(SEND_DELAY)
}
function schedule(delay: number) {
  if (!ready || off || timer !== undefined) return
  timer = setTimeout(() => {
    timer = undefined
    void flush()
  }, delay)
}

function watch() {
  store = window.localStorage
  const proto = Object.getPrototypeOf(store) as Storage
  native = { getItem: proto.getItem, setItem: proto.setItem, removeItem: proto.removeItem }
  proto.getItem = function (this: Storage, key: string) {
    const value = native.getItem.call(this, key)
    if (this === store && LISTS.has(String(key))) noticed(String(key), value)
    return value
  }
  proto.setItem = function (this: Storage, key: string, value: string) {
    const before = this === store ? read(String(key)) : null
    native.setItem.call(this, key, value) // a full store is still the caller's error
    if (this === store && LISTS.has(String(key))) seen.set(String(key), String(value))
    if (this === store) changed(String(key), before)
  }
  proto.removeItem = function (this: Storage, key: string) {
    const before = this === store ? read(String(key)) : null
    native.removeItem.call(this, key)
    if (this === store && LISTS.has(String(key))) seen.set(String(key), null)
    if (this === store) changed(String(key), before)
  }
}

function localKeys(): string[] {
  return Array.from({ length: store.length }, (_, i) => store.key(i) ?? '').filter(mirrored)
}

// ---- Joining what two browsers saved ----------------------------------------------------
function list(raw: string | null): unknown[] {
  const data: unknown = JSON.parse(raw ?? '[]')
  if (!Array.isArray(data)) throw new Error('not a list')
  return data
}
function entries(key: string, raw: string | null): unknown[] {
  if (key !== FACTS) return list(raw)
  return Object.entries(JSON.parse(raw ?? '{}') as object).map(([name, text]) => ({ name, text: text as unknown }))
}
/**
 * The server's value with what this browser changed since `base`. Without a base nothing counts as
 * removed. An entry with a taken name and other content gets a number.
 */
function join(key: string, base: string | null, server: string | null, local: string | null): string | null {
  if (server === base) return local
  if (local === base) return server
  if (key === NOTES) {
    // Joined before: only this browser's part changes
    if (base && server?.endsWith(`\n\n${base}`)) return server.slice(0, -base.length - 2) + (local ? `\n\n${local}` : '')
    if (!server || !local) return server || local
    return server.includes(local) ? server : `${server}\n\n${local}`
  }
  type Entry = { name?: unknown } | null
  try {
    const texts = (raw: string | null) => new Set(entries(key, raw).map((entry) => JSON.stringify(entry)))
    const [before, there, now] = [texts(base), texts(server), texts(local)]
    const added: Entry[] = []
    let all = [...there].filter((text) => now.has(text) || !before.has(text)).map((text) => JSON.parse(text) as Entry)
    for (const text of now) {
      if (before.has(text) || there.has(text)) continue
      let entry = JSON.parse(text) as Entry
      const name = entry?.name
      if (typeof name === 'string') {
        for (let n = 2; [...all, ...added].some((v) => v?.name === entry?.name); n++) entry = { ...entry, name: `${name.slice(0, 54)} (${n})` }
      }
      added.push(entry)
    }
    all = NEWEST_FIRST.has(key) ? [...added, ...all] : [...all, ...added]
    if (key === HISTORY) all = all.slice(0, HISTORY_LENGTH)
    if (all.length === now.size && all.every((entry) => now.has(JSON.stringify(entry)))) return local // only the order differs
    if (key !== FACTS) return JSON.stringify(all)
    return JSON.stringify(Object.fromEntries((all as unknown as { name: string; text: unknown }[]).map((v) => [v.name, v.text])))
  } catch {
    return server ?? local // one of them is damaged
  }
}

// ---- Server to browser ------------------------------------------------------------------
/**
 * What `take` would do with a value of the server: keep the browser's, or store `value`.
 * A browser and a server that never met (the first start after the update in a second browser)
 * join their lists too; for a single choice (theme, split, draft) the server's value counts then.
 */
function resolve(key: string, value: string | null, content: Content): { value: string | null; send: boolean } {
  const local = read(key)
  const before = read(SYNC_KEY)
  const unsent = before === content.id ? read(MARK + key) : null
  if (local === value || (!unsent && (before !== null || local === null))) return { value, send: false }
  if (!LISTS.has(key)) return unsent || value === null ? { value: local, send: true } : { value, send: false }
  const both = join(key, (unsent && markedBase(key)) || null, value, local)
  return { value: both, send: both !== value }
}
function take(content: Content) {
  if (read(SYNC_KEY) === null) {
    // The one saved graph cannot be joined: the browser's becomes an own tool
    const graph = read(GRAPH)
    const other = content.values[GRAPH]
    if (graph && other && graph !== other) {
      try {
        write(TOOLS, JSON.stringify([...list(read(TOOLS) ?? '[]'), { name: 'Graph', nodes: JSON.parse(graph) }]))
      } catch {
        /* damaged graph or list: nothing to keep */
      }
    }
  }
  const missing = localKeys().filter((key) => !(key in content.values))
  for (const [key, value] of Object.entries(content.values)) {
    if (!mirrored(key)) continue
    const result = resolve(key, value, content)
    try {
      write(key, result.value)
    } catch {
      unread.add(key)
      report({ kind: 'failed', detail: '' })
      continue
    }
    write(MARK + key, null)
    known.set(key, { mine: value, theirs: value, tag: content.tags?.[key] ?? '' })
    if (result.send) mark(key)
  }
  missing.forEach(mark)
  write(SYNC_KEY, content.id)
  ready = true
  schedule(0)
}

async function load(signal?: AbortSignal): Promise<Content | null> {
  const res = await fetch(ENDPOINT, { signal, credentials: 'same-origin' })
  if (res.status === 403 || res.status === 404) {
    off = true // not allowed here (Enterprise policy) or an older server: only this browser keeps it
    return null
  }
  if (!res.ok) throw new Error(String(res.status))
  return (await res.json()) as Content
}

/** The page already runs: only take the content if that changes nothing it has read. */
async function catchUp() {
  try {
    const content = await load()
    if (!content) return
    const same = Object.entries(content.values).every(
      ([key, value]) => !mirrored(key) || resolve(key, value, content).value === read(key),
    )
    if (same) take(content)
    else report({ kind: 'late' })
  } catch {
    setTimeout(() => void catchUp(), 5000)
  }
}

/** Brings the saved content into localStorage. Never fails and never waits long. */
export async function hydrate(timeout = START_TIMEOUT): Promise<void> {
  try {
    watch()
  } catch {
    return // this browser blocks its store: the page works without saved content, as before
  }
  window.studioFlush = flush
  window.addEventListener('pagehide', leave)
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') void flush()
  })
  try {
    const content = await load(AbortSignal.timeout(timeout))
    if (content) take(content)
  } catch {
    // Changes made until the server answers start from what this browser had
    if (read(SYNC_KEY) !== null) {
      for (const key of LISTS) known.set(key, { mine: read(key), theirs: read(key), tag: '' })
    }
    setTimeout(() => void catchUp(), 1000)
  }
}

// ---- Browser to server ------------------------------------------------------------------
function put(key: string, value: string | null, tag?: string) {
  // Half of a cut emoji is not valid text for the server
  const text = value?.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, '\uFFFD') ?? null
  const body = JSON.stringify({ id: read(SYNC_KEY), values: { [key]: text }, base: tag === undefined ? undefined : { [key]: tag } })
  return fetch(ENDPOINT, {
    method: 'PUT',
    credentials: 'same-origin',
    // goes on when the page closes; the browser refuses larger ones, their mark stays
    keepalive: body.length < KEEPALIVE_BYTES,
    headers: { 'Content-Type': 'application/json', 'X-Cloudfree-Lang': document.documentElement.lang },
    body,
  })
}

type Answer = { detail?: unknown; code?: string; value?: string | null; tag?: string; tags?: Record<string, string> }

/** Sends one value; never rejects. What did not arrive waits again. */
async function deliver(key: string): Promise<void> {
  const local = read(key)
  const mine = seen.has(key) ? seen.get(key)! : local
  const then = LISTS.has(key) ? (known.get(key) ?? NOTHING) : null
  const value = then && then.mine !== then.theirs ? join(key, then.mine, then.theirs, local) : local
  waiting.delete(key)
  try {
    const res = await put(key, value, then?.tag)
    const answer = (await res.json().catch(() => ({}))) as Answer
    if (res.ok) {
      if (then) known.set(key, { mine, theirs: value, tag: answer.tags?.[key] ?? '' })
      const same = read(key) === local
      if (same || waiting.has(key)) write(MARK + key, null)
      if (!same && waiting.has(key)) mark(key) // changed again meanwhile: from what was just sent
      refused.delete(key)
    } else if (res.status === 403) {
      off = true
    } else if (answer.code === 'replaced') {
      ready = false
      report({ kind: 'replaced' })
    } else if (answer.code === 'changed') {
      const { mine } = known.get(key) ?? NOTHING
      known.set(key, { mine, theirs: answer.value ?? null, tag: answer.tag ?? '' })
      return await deliver(key)
    } else {
      report(answer.code === 'disk_full' ? { kind: 'full' } : { kind: 'failed', detail: typeof answer.detail === 'string' ? answer.detail : '' })
      if (res.status === 413) refused.add(key)
      else waiting.add(key)
    }
  } catch {
    waiting.add(key) // server not there: the app already says so
  }
}

async function send() {
  for (const key of [...waiting]) {
    if (!ready || off) return
    await deliver(key)
  }
  if (!ready || off) return
  // It is only in this browser, and the store of the Mac app does not outlive a change of the mode
  markUnsaved('persist', refused.size > 0)
  if (!waiting.size && !refused.size && !unread.size) {
    report([...known].some(([key, v]) => key !== HISTORY && v.mine !== v.theirs) ? { kind: 'joined' } : null)
  }
  failures = waiting.size ? failures + 1 : 0
  if (waiting.size) schedule(Math.min(60_000, SEND_DELAY * 2 ** failures))
}

/** Sends everything that is not on the server yet. Never rejects (the Mac app waits for it). */
export function flush(): Promise<void> {
  sending = sending.then(send).catch(() => undefined)
  return sending
}

/** The page goes away: one last try that does not wait. Marks stay, so nothing is lost if it fails. */
function leave() {
  if (!ready || off) return
  for (const key of [...waiting]) void deliver(key)
}

declare global {
  interface Window {
    studioFlush?: () => Promise<void>
  }
}
