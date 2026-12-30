/**
 * Find in the open chat: where a text stands in the rendered messages, and painting the hits.
 *
 * The text of a block (paragraph, list item, table cell, code) is read as one string, so that a hit
 * may run across bold words or links. Upper and lower case and accents make no difference, as in the
 * search over all chats. The hits are painted with the CSS Custom Highlight API; a browser without it
 * gets boxes over the text (`hitBoxes`), so nothing in the messages themselves ever changes.
 */
import { foldWithMap } from './chatSearch'

export const FIND_ALL = 'studio-find'
export const FIND_NOW = 'studio-find-now'
/** More would only slow the page down; the number says "2000+" then. */
export const MAX_HITS = 2000

const BLOCKS = 'p, li, td, th, h1, h2, h3, h4, h5, h6, pre, blockquote, dt, dd, summary, figcaption, .msg__bubble, .think__text, .msg-source__text, .msg-source__name, .msg-source__snippet, .msg-source__n'
/** Not text of the chat: controls, headings for the screen reader, measurements, and what is closed. */
const SKIP = 'details:not([open]) > :not(summary), button:not(.msg-source), .sr-only, [aria-hidden="true"], .msg__foot, .msg-user-actions, .answer-history, .answer-extra, textarea, script, style, svg'

export interface Hit {
  range: Range
  /** The message it stands in. */
  turn: HTMLElement | null
}

/** Every place of `query` in `text`, in the characters of the original; hits do not overlap. */
export function findAll(text: string, query: string): [number, number][] {
  const wanted = foldWithMap(query.trim().replace(/\s+/g, ' ')).folded
  if (!wanted) return []
  const { folded, map } = foldWithMap(text)
  const out: [number, number][] = []
  for (let at = folded.indexOf(wanted); at >= 0; at = folded.indexOf(wanted, at + wanted.length)) {
    let end = map[at + wanted.length - 1] + 1
    // an accent that is a character of its own belongs to its letter
    while (/\p{M}/u.test(text[end] ?? '')) end++
    out.push([map[at], end])
  }
  return out
}

/** Hits in what is on the page, from top to bottom. */
export function findHits(root: ParentNode, query: string): Hit[] {
  const hits: Hit[] = []
  if (!query.trim()) return hits
  let block: Element | null = null
  let nodes: { node: Text; at: number }[] = []
  let text = ''
  const flush = () => {
    for (const [from, to] of nodes.length ? findAll(text, query) : []) {
      if (hits.length >= MAX_HITS) break
      const start = nodes.findLast((n) => n.at <= from)!
      const end = nodes.findLast((n) => n.at < to)!
      const range = document.createRange()
      range.setStart(start.node, from - start.at)
      range.setEnd(end.node, to - end.at)
      hits.push({ range, turn: start.node.parentElement?.closest<HTMLElement>('.msg-turn') ?? null })
    }
    nodes = []
    text = ''
  }
  const walker = document.createTreeWalker(root as Node, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, (node) => {
    if (node.nodeType === Node.TEXT_NODE) return NodeFilter.FILTER_ACCEPT
    const el = node as Element
    // the view may hide parts ("Answers only"): a hit nobody can see is none
    if (el.matches(SKIP) || (el.checkVisibility?.() === false && getComputedStyle(el).display !== 'contents')) return NodeFilter.FILTER_REJECT
    return el.tagName === 'BR' ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP
  })
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.nodeType !== Node.TEXT_NODE) {
      text += ' '
      continue
    }
    const value = node.nodeValue ?? ''
    const own = node.parentElement?.closest(BLOCKS) ?? node.parentElement
    if (own !== block) {
      flush()
      block = own
    }
    if (!value) continue
    nodes.push({ node: node as Text, at: text.length })
    text += value
  }
  flush()
  return hits
}

type Registry = { set: (name: string, h: unknown) => void; delete: (name: string) => void }
const registry = () => (globalThis as { CSS?: { highlights?: Registry } }).CSS?.highlights
const Highlighter = () => (globalThis as { Highlight?: new (...ranges: Range[]) => { priority: number } }).Highlight

/** Can this browser paint ranges itself? */
export const canPaint = () => !!registry() && !!Highlighter()

export function paint(hits: Hit[], now: number) {
  const css = registry()
  const Make = Highlighter()
  if (!css || !Make) return
  if (!hits.length) return clearPaint()
  css.set(FIND_ALL, new Make(...hits.map((h) => h.range)))
  const current = hits[now]
  if (!current) return void css.delete(FIND_NOW)
  const mark = new Make(current.range)
  mark.priority = 1
  css.set(FIND_NOW, mark)
}

export function clearPaint() {
  registry()?.delete(FIND_ALL)
  registry()?.delete(FIND_NOW)
}

export interface Box {
  top: number
  left: number
  width: number
  height: number
  now: boolean
}

/** Without the Highlight API: where the hits lie inside `area` (which is `position: relative`). */
export function hitBoxes(hits: Hit[], now: number, area: HTMLElement): Box[] {
  const base = area.getBoundingClientRect()
  return hits.slice(0, 400).flatMap((hit, i) =>
    [...hit.range.getClientRects()].map((r) => ({ top: r.top - base.top, left: r.left - base.left, width: r.width, height: r.height, now: i === now })),
  )
}
