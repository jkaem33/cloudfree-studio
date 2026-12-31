/**
 * Pure helpers for the chat answer stream: numbering/dedup of resumed events, batching of
 * tokens to one state write per frame, and parsing of the server's events. No React here,
 * so all of it runs under Vitest.
 */
import { parseEventId } from '../api/sse'
import { t } from '../i18n'
import type { ChatAuftrag, ChatContextInfo, ChatMeterInfo, MessageStats } from '../api/types'
import type { NoteSuggestion } from '../api/sources'
import type { ConnectionCall } from '../lib/connections'
import { parseContext, parseMeter } from '../lib/meter'
import { ownWords } from '../lib/quotes'

// ---- numbered events (resume with ?after=n) --------------------------------------------

/**
 * Remembers which numbered events ("<run>-<n>") of one answer were applied already.
 * Binds to the first run it sees; events of another run are refused, so a resumed stream
 * can never mix two answers. Events without a number always pass.
 */
export class SeqGate {
  run: string | null = null
  last = 0

  accept(id: string | undefined): boolean {
    const p = parseEventId(id)
    if (!p) return true
    if (this.run === null) this.run = p.run
    else if (this.run !== p.run) return false
    if (p.seq <= this.last) return false
    this.last = p.seq
    return true
  }

  /** Query string for GET /api/chats/{id}/stream: the events after the last one applied. */
  resumeQuery(): string {
    const q = new URLSearchParams({ after: String(this.last) })
    if (this.run) q.set('run', this.run)
    return q.toString()
  }
}

// ---- token batching -------------------------------------------------------------------

export interface TextDelta {
  content: string
  thinking: string
}

export interface FrameScheduler {
  request: (cb: () => void) => number
  cancel: (handle: number) => void
}

/** requestAnimationFrame where there is one (browser), a 16 ms timer otherwise. */
export const frameScheduler: FrameScheduler =
  typeof requestAnimationFrame === 'function'
    ? { request: (cb) => requestAnimationFrame(cb), cancel: (h) => cancelAnimationFrame(h) }
    : { request: (cb) => setTimeout(cb, 16) as unknown as number, cancel: (h) => clearTimeout(h) }

export interface TextBatcher {
  push(kind: 'content' | 'thinking', text: string): void
  /** Write what is buffered now (before done/error, or when the stream ends). */
  flush(): void
  /** Drop what is buffered without writing it. */
  cancel(): void
  readonly pending: boolean
}

/**
 * Collect token and thinking text and hand it to `write` at most once per animation frame.
 * Hidden tabs get no frames: the text waits and arrives in one write when the tab is back.
 */
export function createTextBatcher(write: (d: TextDelta) => void, scheduler: FrameScheduler = frameScheduler): TextBatcher {
  let content = ''
  let thinking = ''
  let handle: number | null = null
  const run = () => {
    handle = null
    if (!content && !thinking) return
    const d = { content, thinking }
    content = ''
    thinking = ''
    write(d)
  }
  return {
    push(kind, text) {
      if (!text) return
      if (kind === 'content') content += text
      else thinking += text
      if (handle === null) handle = scheduler.request(run)
    },
    flush() {
      if (handle !== null) scheduler.cancel(handle)
      run()
    },
    cancel() {
      if (handle !== null) scheduler.cancel(handle)
      handle = null
      content = ''
      thinking = ''
    },
    get pending() {
      return content.length > 0 || thinking.length > 0
    },
  }
}

// ---- server events --------------------------------------------------------------------

export function parseStats(data: unknown): MessageStats | null {
  if (!data || typeof data !== 'object') return null
  const d = data as Record<string, unknown>
  const s = (d.stats && typeof d.stats === 'object' ? d.stats : d) as Record<string, unknown>
  const num = (k: string) => (typeof s[k] === 'number' ? (s[k] as number) : undefined)
  const stats: MessageStats = {
    tokens: num('tokens') ?? num('completion_tokens') ?? num('generated_tokens'),
    tokens_per_second: num('tokens_per_second') ?? num('tps') ?? num('tok_s'),
    seconds: num('seconds') ?? num('duration') ?? num('duration_seconds'),
    thinking_seconds: num('thinking_seconds'),
  }
  if (stats.tokens == null && stats.tokens_per_second == null && stats.seconds == null) return null
  // optional extras: only set when the server sent them, so equality checks stay simple
  if (typeof s.finish_reason === 'string') stats.finish_reason = s.finish_reason
  const ctx = num('context_tokens')
  if (ctx != null) stats.context_tokens = ctx
  const first = num('first_token_seconds')
  if (first != null) stats.first_token_seconds = first
  const cont = num('continued')
  if (cont != null) stats.continued = cont
  if (s.thinking_cut === true) stats.thinking_cut = true
  if (s.thinking_unlimited === true) stats.thinking_unlimited = true
  if (typeof s.model === 'string' && s.model) stats.model = s.model
  if (s.profile === 'praezise' || s.profile === 'normal' || s.profile === 'kreativ') stats.profile = s.profile
  return stats
}

/** What a `done` event says about the finished answer. */
export interface DoneInfo {
  stats: MessageStats | null
  stopped: boolean
  /** Id of the saved message, if the server saved one. */
  id: string | null
  /** Images Qwen ordered in this answer (tool "bild_erzeugen"); null = none. */
  auftraege: ChatAuftrag[] | null
  /** Calls beyond the 4 images Studio orders per answer; null = none dropped. */
  zuViele: number | null
  /** Skills the model fetched for the answer. */
  skills: { id: string; name: string }[] | null
  /** A note the model suggests with the answer. */
  notes: NoteSuggestion[] | null
  /** What it asked connected programs. */
  calls: ConnectionCall[] | null
  /** The chat's context after this answer (2.1 servers); null = not sent. */
  context: ChatContextInfo | null
  /** The chat's meter after this answer (2.1 servers); null = not sent. */
  meter: ChatMeterInfo | null
}

/** Server: done = {stats: {..., finish_reason}, message: {id, stopped, ...} | null}. */
export function parseDone(data: unknown, stopping = false): DoneInfo {
  const d = (data && typeof data === 'object' ? data : {}) as Record<string, unknown>
  const saved = (d.message && typeof d.message === 'object' ? d.message : {}) as Record<string, unknown>
  const st = (d.stats && typeof d.stats === 'object' ? d.stats : {}) as Record<string, unknown>
  const id = typeof saved.id === 'string' ? saved.id : typeof d.message_id === 'string' ? d.message_id : null
  return {
    stats: parseStats(data),
    stopped: d.stopped === true || saved.stopped === true || st.finish_reason === 'stopped' || stopping,
    id,
    auftraege: Array.isArray(saved.auftraege) ? (saved.auftraege as ChatAuftrag[]) : null,
    skills: Array.isArray(saved.skills) ? (saved.skills as { id: string; name: string }[]) : null,
    notes: Array.isArray(saved.note_suggestions) ? (saved.note_suggestions as NoteSuggestion[]) : null,
    calls: Array.isArray(saved.calls) ? (saved.calls as ConnectionCall[]) : null,
    zuViele: typeof saved.auftraege_zu_viele === 'number' && saved.auftraege_zu_viele > 0 ? saved.auftraege_zu_viele : null,
    context: parseContext(d.context),
    meter: parseMeter(d.meter),
  }
}

/** Same rule as the server (chats.auto_title): one line, at most 48 characters, without a quote above the own words. */
export function autoTitle(text: string, limit = 48): string {
  const clean = ownWords(text).split(/\s+/).filter(Boolean).join(' ')
  if (!clean) return t('chat.view.newChat')
  if (clean.length <= limit) return clean
  let cut = clean.slice(0, limit - 1)
  const space = cut.lastIndexOf(' ')
  if (space >= Math.floor(limit / 2)) cut = cut.slice(0, space)
  return cut.replace(/[ ,.;:\-–]+$/, '') + '…'
}

export function waitSecondsOf(data: unknown): number | null {
  if (!data || typeof data !== 'object') return null
  const d = data as Record<string, unknown>
  for (const k of ['expected_seconds', 'eta_seconds', 'seconds', 'wait_seconds']) {
    if (typeof d[k] === 'number') return d[k] as number
  }
  return null
}

/** Pause for `ms`, or reject with AbortError as soon as `signal` aborts. */
export function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Abgebrochen', 'AbortError'))
      return
    }
    const t = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(t)
      reject(new DOMException('Abgebrochen', 'AbortError'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}
