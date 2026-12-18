import type { ChatContextInfo, ChatMeterInfo, ChatMeterLast, MessageStats } from '../api/types'

/**
 * The chat meter (2.1): context fill, speed and time of the answers. Pure helpers, so the
 * numbers can be tested without React. The server sends `meter` with the chat and with every
 * `done` event; an older server does not, and then the meter is computed from the messages'
 * saved stats (the same rule as the server's chat_meter()).
 */

export type MeterLevel = 'none' | 'ok' | 'warn' | 'full'

/** none: no count yet; warn: from warn_at on; full: at or over the limit. */
export function meterLevel(ctx: ChatContextInfo | null | undefined): MeterLevel {
  if (!ctx || ctx.tokens == null || !(ctx.limit > 0)) return 'none'
  if (ctx.tokens >= ctx.limit) return 'full'
  if (ctx.tokens >= ctx.warn_at) return 'warn'
  return 'ok'
}

/** Share of the context in use, 0..1 (capped, so the bar never overflows). */
export function meterShare(ctx: ChatContextInfo | null | undefined): number {
  if (!ctx || ctx.tokens == null || !(ctx.limit > 0)) return 0
  return Math.max(0, Math.min(1, ctx.tokens / ctx.limit))
}

/** Whole percent of the context in use (may exceed 100 when the count is over the limit). */
export function meterPercent(ctx: ChatContextInfo | null | undefined): number {
  if (!ctx || ctx.tokens == null || !(ctx.limit > 0)) return 0
  return Math.round((ctx.tokens / ctx.limit) * 100)
}

interface MeterMessage {
  role: string
  stats?: MessageStats | null
  created_at?: string
  pending?: boolean
}

const finite = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n)

/** The meter from the messages' stats: last answer, total answer time, number of answers. */
export function meterFromMessages(messages: readonly MeterMessage[]): ChatMeterInfo {
  let last: ChatMeterLast | null = null
  let total = 0
  let answers = 0
  for (const m of messages) {
    if (m.role !== 'assistant' || m.pending || !m.stats) continue
    const s = m.stats
    if (!finite(s.seconds) && !finite(s.tokens_per_second) && !finite(s.tokens)) continue
    answers += 1
    if (finite(s.seconds)) total += s.seconds
    last = {
      tokens_per_second: finite(s.tokens_per_second) ? s.tokens_per_second : 0,
      seconds: finite(s.seconds) ? s.seconds : 0,
      first_token_seconds: finite(s.first_token_seconds) ? s.first_token_seconds : null,
      tokens: finite(s.tokens) ? s.tokens : 0,
      thinking_seconds: finite(s.thinking_seconds) && s.thinking_seconds > 0 ? s.thinking_seconds : null,
      at: m.created_at ?? null,
    }
  }
  return { last, total_seconds: total, answers }
}

/** A `meter` object from the server, checked field by field (an unknown shape gives null). */
export function parseMeter(data: unknown): ChatMeterInfo | null {
  if (!data || typeof data !== 'object') return null
  const d = data as Record<string, unknown>
  if (!finite(d.total_seconds) || !finite(d.answers)) return null
  let last: ChatMeterLast | null = null
  if (d.last && typeof d.last === 'object') {
    const l = d.last as Record<string, unknown>
    last = {
      tokens_per_second: finite(l.tokens_per_second) ? l.tokens_per_second : 0,
      seconds: finite(l.seconds) ? l.seconds : 0,
      first_token_seconds: finite(l.first_token_seconds) ? l.first_token_seconds : null,
      tokens: finite(l.tokens) ? l.tokens : 0,
      thinking_seconds: finite(l.thinking_seconds) && l.thinking_seconds > 0 ? l.thinking_seconds : null,
      at: typeof l.at === 'string' ? l.at : null,
    }
  }
  return { last, total_seconds: d.total_seconds, answers: d.answers }
}

/** A `context` object from the server ({tokens, limit, warn_at, estimated?}); null if malformed. */
export function parseContext(data: unknown): ChatContextInfo | null {
  if (!data || typeof data !== 'object') return null
  const d = data as Record<string, unknown>
  if (!finite(d.limit) || !finite(d.warn_at)) return null
  if (d.tokens !== null && !finite(d.tokens)) return null
  const ctx: ChatContextInfo = { tokens: d.tokens as number | null, limit: d.limit, warn_at: d.warn_at }
  if (typeof d.estimated === 'boolean') ctx.estimated = d.estimated
  return ctx
}
