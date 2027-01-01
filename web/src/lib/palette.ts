/**
 * Pure helpers for the command palette (⌘K) and the gallery's multi-select.
 * No React here, so Vitest can check them directly.
 */
import { foldSearch } from './format'
import { t } from '../i18n'

/** A sheet number as people type it: "B-0012", "b12", "B 12", "0012" or "12" (mirrors the server). */
const SHEET_QUERY_RE = /^\s*(?:b\s*-?\s*)?0*(\d{1,9})\s*$/i

/** "B-0012" for a typed sheet number, else null. */
export function sheetQuery(q: string): string | null {
  const m = SHEET_QUERY_RE.exec(q)
  if (!m) return null
  const n = Number(m[1])
  return `B-${String(n).padStart(4, '0')}`
}

/**
 * How well `text` matches the query; 0 = not at all. Every word of the query must occur
 * (folded: "brücke" finds "bruecke"). A match at the start of the text, or at the start of a
 * word, ranks higher than one in the middle of a word.
 */
export function matchScore(text: string, query: string): number {
  const terms = foldSearch(query).split(/\s+/).filter(Boolean)
  if (!terms.length) return 1
  const hay = foldSearch(text)
  let score = 0
  for (const t of terms) {
    const at = hay.indexOf(t)
    if (at < 0) return 0
    if (at === 0) score += 4
    else if (/[\s\-–(„"/·]/.test(hay[at - 1])) score += 3
    else score += 1
  }
  return score
}

/** Items that match, best first; equal scores keep their given order. */
export function rank<T>(items: readonly T[], query: string, text: (item: T) => string): T[] {
  if (!query.trim()) return [...items]
  return items
    .map((item, i) => ({ item, i, s: matchScore(text(item), query) }))
    .filter((x) => x.s > 0)
    .sort((a, b) => b.s - a.s || a.i - b.i)
    .map((x) => x.item)
}

/** Two forms of one word: "dunkler" and "dunkel", "Sicherungen" and "Sicherung", "deleting" and "delete". */
function sameStem(a: string, b: string): boolean {
  let n = 0
  while (n < a.length && n < b.length && a[n] === b[n]) n++
  return n >= Math.max(4, Math.min(a.length, b.length) - 2) && n >= Math.max(a.length, b.length) - 4
}

/**
 * The commands that fit, best first. Its own name counts more than the other words it is known by. When nothing
 * fits to the letter, other forms of the words do. `label`: what the list shows, if that is more than the name.
 */
export function rankCommands<T>(items: readonly T[], query: string, name: (item: T) => string, words: (item: T) => string, label = name): T[] {
  const split = (text: string) => foldSearch(text).split(/[\s,;:()„“”"/-]+/).filter(Boolean)
  const terms = split(query)
  if (!terms.length) return [...items]
  const all = items.map((item, i) => ({ item, i, name: foldSearch(name(item)), words: split(words(item)) }))
  // several words that stand like this in the name, or first in the others (the name of its menu), belong together: "answer style"
  const phrase = terms.length > 1 ? ` ${terms.join(' ')} ` : null
  const together = (x: (typeof all)[number]) => (phrase && (` ${split(x.name).join(' ')} `.includes(phrase) || ` ${x.words.join(' ')} `.startsWith(phrase)) ? 3 : 0)
  // "Antwortstil" means the entries that begin with it, not one that only stands in the menu of that name
  const typed = foldSearch(query).trim()
  const begins = (item: T) => (foldSearch(label(item)).startsWith(typed) ? 1 : 0)
  const by = (score: (x: (typeof all)[number], term: string) => number) =>
    all
      .map((x) => ({ x, scores: terms.map((term) => score(x, term)) }))
      .filter(({ scores }) => scores.every((s) => s > 0))
      .map(({ x, scores }) => ({ ...x, s: scores.reduce((sum, s) => sum + s, together(x) + begins(x.item)) }))
      .sort((a, b) => b.s - a.s || a.i - b.i)
      .map((x) => x.item)
  const fits = by((x, term) =>
    // a whole word comes before what only begins like it: "delete chat" does not mean "Deleted chats"
    2 * matchScore(x.name, term) + (split(x.name).includes(term) ? 1 : 0) || Math.max(0, ...x.words.map((w) => (w === term ? 4 : w.startsWith(term) ? 3 : w.includes(term) ? 1 : 0))))
  if (fits.length) return fits
  return by((x, term) => (`${x.name} ${x.words.join(' ')}`.split(/\s+/).some((w) => sameStem(w, term)) ? 1 : 0))
}

/** The ids from `a` to `b` (both included) in the order the gallery shows them. */
export function rangeIds(order: readonly string[], a: string, b: string): string[] {
  const i = order.indexOf(a)
  const j = order.indexOf(b)
  if (i < 0 || j < 0) return j >= 0 ? [b] : []
  const [from, to] = i <= j ? [i, j] : [j, i]
  return order.slice(from, to + 1)
}

/**
 * The next selection after a click on `id`. ⌘/Strg toggles one tile, ⇧ adds the range from the
 * last clicked tile; without a key a tile toggles only while a selection exists (otherwise the
 * click opens the viewer and this returns null).
 */
export function nextSelection(
  selected: ReadonlySet<string>,
  order: readonly string[],
  anchor: string | null,
  id: string,
  keys: { toggle: boolean; range: boolean },
): Set<string> | null {
  if (keys.range && anchor && anchor !== id && order.includes(anchor)) {
    const next = new Set(selected)
    for (const x of rangeIds(order, anchor, id)) next.add(x)
    return next
  }
  if (keys.toggle || keys.range || selected.size > 0) {
    const next = new Set(selected)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    return next
  }
  return null
}

/** "1 image" / "3 images" (German "1 Bild" / "3 Bilder"), in the UI language. */
export function bilder(n: number): string {
  return t('common.count.images', { count: n })
}

/** The server takes at most this many ids per bulk request (POST /api/images/sammel). */
export const BULK_LIMIT = 200

export interface BulkResult<T> {
  ok: string[]
  fehlt: string[]
  images: T[]
}

/**
 * Run a bulk action in requests of at most `size` ids and merge the answers, so "Select
 * all" works for galleries with more than 200 loaded images. A chunk whose images
 * are all gone (404) counts as missing; any other error stops and is thrown. If nothing
 * at all worked, the last 404 is thrown, like a single request would.
 */
export async function inChunks<T>(
  ids: readonly string[],
  send: (chunk: string[]) => Promise<BulkResult<T>>,
  size: number = BULK_LIMIT,
): Promise<BulkResult<T>> {
  const out: BulkResult<T> = { ok: [], fehlt: [], images: [] }
  let notFound: unknown = null
  for (let i = 0; i < ids.length; i += size) {
    const chunk = ids.slice(i, i + size)
    try {
      const r = await send(chunk)
      out.ok.push(...r.ok)
      out.fehlt.push(...r.fehlt)
      out.images.push(...r.images)
    } catch (err) {
      if ((err as { status?: number } | null)?.status !== 404) throw err
      notFound = err
      out.fehlt.push(...chunk)
    }
  }
  if (!out.ok.length && notFound) throw notFound
  return out
}

/**
 * A one-line excerpt of `text` around the first match of the query (folded like the search:
 * "brenner" finds "Brenner", "bruecke" finds "Brücke"), at most `max` characters with "…"
 * where it was cut. Without a match, or when the match is near the start, the start of the text.
 */
export function promptSnippet(text: string, query: string, max = 80): string {
  const p = text.trim().replace(/\s+/g, ' ')
  const cutEnd = (s: string, limit: number) => (s.length > limit ? `${s.slice(0, limit - 1).trimEnd()}…` : s)
  if (p.length <= max) return p
  const terms = foldSearch(query).split(/\s+/).filter(Boolean)
  // fold character by character and remember where each folded character came from
  let folded = ''
  const from: number[] = []
  for (let i = 0; i < p.length; i++) {
    const f = foldSearch(p[i])
    folded += f
    for (let k = 0; k < f.length; k++) from.push(i)
  }
  let at = -1
  for (const t of terms) {
    const j = folded.indexOf(t)
    if (j >= 0 && (at < 0 || j < at)) at = j
  }
  const hit = at >= 0 ? from[at] : 0
  const lead = Math.round(max * 0.3)
  if (hit <= lead + 10) return cutEnd(p, max)
  let start = hit - lead
  // begin at a word if one starts close by
  const space = p.lastIndexOf(' ', start)
  if (space >= 0 && start - space <= 12) start = space + 1
  return `…${cutEnd(p.slice(start), max - 1)}`
}
