/**
 * Page references in answers about an attached PDF ("(S. 3)", "Seite 12") become links to
 * "#seite-3"; the Markdown renderer turns those into buttons that open the page. A remark
 * plugin on the syntax tree, so code, links and formulas are never touched.
 */

interface MdNode {
  type: string
  value?: string
  url?: string
  children?: MdNode[]
}

export const PAGE_HREF = '#seite-'
/** Matches "S. 3", "Seite 3", "p. 3", "page 3" and "slide 3" (German and English answers); a surrounding "(…)" is folded into the link. */
const PAGE_RE = /(?<![\p{L}\p{N}])(S\.|Seite|Seiten|p\.|pp\.|[Pp]age|[Pp]ages|[Ss]lide|Folie)\s?(\d{1,4})(?![\p{N}])/gu
const SKIP = new Set(['code', 'inlineCode', 'link', 'linkReference', 'definition', 'math', 'inlineMath', 'html'])

/** Split one text into text and link nodes. Pages outside 1..maxPage stay text. */
export function splitPages(value: string, maxPage: number): MdNode[] {
  const out: MdNode[] = []
  let last = 0
  PAGE_RE.lastIndex = 0
  for (let m = PAGE_RE.exec(value); m; m = PAGE_RE.exec(value)) {
    const n = Number(m[2])
    if (n < 1 || n > maxPage) continue
    let start = m.index
    let end = m.index + m[0].length
    // "(S. 3)" becomes one chip "S. 3": the brackets would only frame the chip
    if (value[start - 1] === '(' && value[end] === ')' && start - 1 >= last) {
      start -= 1
      end += 1
    }
    if (start > last) out.push({ type: 'text', value: value.slice(last, start) })
    out.push({ type: 'link', url: `${PAGE_HREF}${n}`, children: [{ type: 'text', value: m[0] }] })
    last = end
  }
  if (last === 0) return [{ type: 'text', value }]
  if (last < value.length) out.push({ type: 'text', value: value.slice(last) })
  return out
}

function walk(node: MdNode, maxPage: number) {
  if (!node.children || SKIP.has(node.type)) return
  const next: MdNode[] = []
  for (const child of node.children) {
    if (child.type === 'text' && child.value) next.push(...splitPages(child.value, maxPage))
    else {
      walk(child, maxPage)
      next.push(child)
    }
  }
  node.children = next
}

/** remark plugin: `[remarkPageLinks, { maxPage }]`. */
export function remarkPageLinks(options: { maxPage: number }) {
  return (tree: MdNode) => walk(tree, Math.max(0, options?.maxPage ?? 0))
}

/** Page number from a link made by remarkPageLinks, else null. */
export function pageFromHref(href: string | undefined): number | null {
  if (!href?.startsWith(PAGE_HREF)) return null
  const n = Number(href.slice(PAGE_HREF.length))
  return Number.isInteger(n) && n > 0 ? n : null
}
