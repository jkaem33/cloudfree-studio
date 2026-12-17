/**
 * Source markers in answers with passages from your folders ("[W1]", "[W2, W3]") become links to
 * "#wissen-1"; the Markdown renderer turns those into small buttons that open the passage.
 * A remark plugin on the syntax tree (like pageLinks), so code, links and formulas stay untouched.
 */

import { t } from '../i18n'

interface MdNode {
  type: string
  value?: string
  url?: string
  children?: MdNode[]
}

export const SOURCE_HREF = '#wissen-'
/**
 * "[W1]" or a list "[W1, W3]"; the numbers are taken one by one. Qwen often writes "([W1])":
 * the round brackets around a marker go with it, the pill alone reads cleaner than "( W1 )".
 */
const SOURCE_RE = /(\(\s*)?\[(W\d{1,2}(?:\s*[,;]\s*W\d{1,2})*)\](\s*\))?/g
const SKIP = new Set(['code', 'inlineCode', 'link', 'linkReference', 'definition', 'math', 'inlineMath', 'html'])

/** Split one text into text and link nodes. Numbers outside 1..max stay text. */
export function splitSources(value: string, max: number): MdNode[] {
  const out: MdNode[] = []
  let last = 0
  SOURCE_RE.lastIndex = 0
  for (let m = SOURCE_RE.exec(value); m; m = SOURCE_RE.exec(value)) {
    const nums = m[2].split(/\s*[,;]\s*/).map((x) => Number(x.slice(1)))
    if (!nums.every((n) => n >= 1 && n <= max)) continue
    // only a pair of brackets goes with the marker; a lone "(" or ")" stays text
    const both = Boolean(m[1] && m[3])
    const start = m.index + (m[1] && !both ? m[1].length : 0)
    const end = m.index + m[0].length - (m[3] && !both ? m[3].length : 0)
    if (start > last) out.push({ type: 'text', value: value.slice(last, start) })
    nums.forEach((n, i) => {
      if (i > 0) out.push({ type: 'text', value: ' ' })
      out.push({ type: 'link', url: `${SOURCE_HREF}${n}`, children: [{ type: 'text', value: `W${n}` }] })
    })
    last = end
  }
  if (last === 0) return [{ type: 'text', value }]
  if (last < value.length) out.push({ type: 'text', value: value.slice(last) })
  return out
}

function walk(node: MdNode, max: number) {
  if (!node.children || SKIP.has(node.type)) return
  const next: MdNode[] = []
  for (const child of node.children) {
    if (child.type === 'text' && child.value) next.push(...splitSources(child.value, max))
    else {
      walk(child, max)
      next.push(child)
    }
  }
  node.children = next
}

/** remark plugin: `[remarkSourceLinks, { max }]` (max = number of passages of the question). */
export function remarkSourceLinks(options: { max: number }) {
  return (tree: MdNode) => walk(tree, Math.max(0, options?.max ?? 0))
}

/** Passage number from a link made by remarkSourceLinks, else null. */
export function sourceFromHref(href: string | undefined): number | null {
  if (!href?.startsWith(SOURCE_HREF)) return null
  const n = Number(href.slice(SOURCE_HREF.length))
  return Number.isInteger(n) && n > 0 ? n : null
}

/** "p. 3" for a PDF page, "from line 12" for a text file, else "" (German "S. 3", "ab Zeile 12"). */
export function passagePlace(p: { seite?: number | null; zeile?: number | null }): string {
  // page and line numbers as digits, without grouping ("line 1200", not "1,200")
  if (p.seite) return t('shell.place.page', { n: String(p.seite) })
  if (p.zeile) return t('shell.place.fromLine', { n: String(p.zeile) })
  return ''
}
