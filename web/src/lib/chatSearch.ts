/**
 * Chat search on the client: rendering the server's hits and showing the found message.
 *
 * The server folds text (lower case, no accents, ß → ss) and returns its search words in that
 * form. To mark them in the open chat, the same folding runs here over the visible text, and
 * the CSS Custom Highlight API paints the ranges (no DOM changes; browsers without it simply
 * show the message without marks).
 */

export const CHAT_FOCUS_EVENT = 'studio:chat-focus'
export const FOUND_HIGHLIGHT = 'studio-found'

export interface ChatFocus {
  chatId: string
  messageId: string | null
  terms: string[]
  /** The hit is in an attached document: open its page view there. */
  document?: { id: string; page: number | null } | null
}

/** Open a chat at a search hit: ChatView scrolls the message into view and marks the words. */
export function focusChatMessage(detail: ChatFocus) {
  window.dispatchEvent(new CustomEvent<ChatFocus>(CHAT_FOCUS_EVENT, { detail }))
}

/** Folded text and, per folded character, its index in the original (like the server). */
export function foldWithMap(text: string): { folded: string; map: number[] } {
  let folded = ''
  const map: number[] = []
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    let f: string
    if (/\s/.test(ch)) f = ' '
    else if (ch.charCodeAt(0) < 128) f = ch.toLowerCase()
    else
      f = ch
        .toLowerCase()
        .replace(/ß/g, 'ss')
        .normalize('NFKD')
        .replace(/\p{M}/gu, '')
    for (let k = 0; k < f.length; k++) {
      folded += f[k]
      map.push(i)
    }
  }
  return { folded, map }
}

/** [start, end) ranges of every term in `text` (original indices), merged and sorted. */
export function findTerms(text: string, terms: string[]): [number, number][] {
  const { folded, map } = foldWithMap(text)
  const found: [number, number][] = []
  for (const t of terms) {
    if (!t) continue
    let at = folded.indexOf(t)
    while (at >= 0) {
      found.push([map[at], map[at + t.length - 1] + 1])
      at = folded.indexOf(t, at + t.length)
    }
  }
  found.sort((a, b) => a[0] - b[0])
  const merged: [number, number][] = []
  for (const [s, e] of found) {
    const last = merged[merged.length - 1]
    if (last && s <= last[1]) last[1] = Math.max(last[1], e)
    else merged.push([s, e])
  }
  return merged
}

/** Text split into plain and marked parts, from [start, end) marks. Bad marks are ignored. */
export function markedParts(text: string, marks: [number, number][] | undefined): { text: string; mark: boolean }[] {
  const out: { text: string; mark: boolean }[] = []
  let at = 0
  for (const [s, e] of [...(marks ?? [])].sort((a, b) => a[0] - b[0])) {
    if (s < at || e <= s || e > text.length) continue
    if (s > at) out.push({ text: text.slice(at, s), mark: false })
    out.push({ text: text.slice(s, e), mark: true })
    at = e
  }
  if (at < text.length) out.push({ text: text.slice(at), mark: false })
  return out
}

type HighlightRegistry = { set: (name: string, h: unknown) => void; delete: (name: string) => void }

/** Paint the terms inside `root`; returns a function that removes the marks again. */
export function highlightTerms(root: HTMLElement, terms: string[]): () => void {
  const css = (globalThis as { CSS?: { highlights?: HighlightRegistry } }).CSS
  const HighlightCtor = (globalThis as { Highlight?: new (...ranges: Range[]) => unknown }).Highlight
  if (!css?.highlights || !HighlightCtor || terms.length === 0) return () => {}
  const ranges: Range[] = []
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const value = node.nodeValue ?? ''
    if (!value.trim()) continue
    for (const [s, e] of findTerms(value, terms)) {
      const r = document.createRange()
      r.setStart(node, s)
      r.setEnd(node, e)
      ranges.push(r)
    }
  }
  if (ranges.length === 0) return () => {}
  css.highlights.set(FOUND_HIGHLIGHT, new HighlightCtor(...ranges))
  return () => css.highlights?.delete(FOUND_HIGHLIGHT)
}
