/**
 * An answer as a page a person can write on: Markdown becomes plain elements, and what stands on the page becomes
 * Markdown again. A block nobody touched keeps its own source to the letter. What has no place on such a page (code,
 * charts, formulas, notes) stands on it as one piece with its source in `data-md`.
 */
import ReactMarkdown, { type Options } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { remarkLimits } from './markdownBlocks'
import { normalizeMath } from './math'
import { mathSource } from './mathSource'
import { remarkPlainStars, writtenNumbers } from './writtenAs'

type Plugins = NonNullable<Options['remarkPlugins']>

export interface Md {
  type: string
  children?: Md[]
  value?: string
  depth?: number
  ordered?: boolean | null
  start?: number | null
  spread?: boolean | null
  checked?: boolean | null
  align?: (string | null)[]
  lang?: string | null
  meta?: string | null
  url?: string
  alt?: string | null
  label?: string | null
  identifier?: string
  position?: { start: { offset?: number }; end: { offset?: number } }
}

export type Parse = (text: string) => Md

/** The parser of the chat, here for its tree instead of what it draws. */
export function parser(math: Plugins = []): Parse {
  return (text) => {
    let tree: Md = { type: 'root', children: [] }
    ReactMarkdown({ children: text, remarkPlugins: [remarkGfm, ...math, remarkLimits, remarkPlainStars, () => (root: unknown) => { tree = root as Md }] })
    return tree
  }
}

const PIECE = '[data-md]'
/** Parts of a line that stand on the page as one piece. */
const PIECES = new Set(['image', 'imageReference', 'linkReference', 'footnoteReference', 'inlineMath', 'html'])
const HEADING = /^H([1-6])$/
const OUTSIDE = /^(?:https?:\/\/|mailto:)/i
const BREAK = /^<br\s*\/?>$/i
const within = (node: Md): [number, number] => [node.position?.start.offset ?? 0, node.position?.end.offset ?? 0]
const sourceOf = (node: Md, text: string) => text.slice(...within(node))
const wordsOf = (node: Md): string => node.value ?? (node.children ?? []).map(wordsOf).join('')
/** Without spaces: two texts that show the same letters. */
const letters = (text: string) => text.replace(/\s+/g, '')

/* ---------- Markdown → page ---------- */

function line(nodes: Md[], into: Node, text: string) {
  const doc = into.ownerDocument!
  const put = (tag: string, node: Md) => {
    const el = into.appendChild(doc.createElement(tag))
    line(node.children ?? [], el, text)
    return el
  }
  for (const node of nodes) {
    if (node.type === 'text') into.appendChild(doc.createTextNode(node.value!.replace(/\n/g, ' ')))
    else if (node.type === 'strong') put('strong', node)
    else if (node.type === 'emphasis') put('em', node)
    else if (node.type === 'delete') put('del', node)
    else if (node.type === 'inlineCode') into.appendChild(doc.createElement('code')).textContent = node.value!
    else if (node.type === 'break' || (node.type === 'html' && BREAK.test(node.value!))) into.appendChild(doc.createElement('br'))
    // without `href`: a click sets the cursor and leads nowhere
    else if (node.type === 'link') Object.assign(put('a', node), { title: node.url }).dataset.url = node.url
    else if (PIECES.has(node.type)) {
      const el = piece(doc, 'span', node.type === 'inlineMath' ? `$$${node.value}$$` : sourceOf(node, text))
      if (node.type === 'html') el.hidden = true
      else if (node.type === 'footnoteReference') el.appendChild(doc.createElement('sup')).textContent = node.label ?? node.identifier ?? ''
      else if (node.type === 'linkReference') el.textContent = wordsOf(node)
      else el.dataset.draw = ''
      into.appendChild(el)
    } else if (node.children) line(node.children, into, text)
    else into.appendChild(doc.createTextNode(node.value ?? ''))
  }
}

function piece(doc: Document, tag: string, md: string): HTMLElement {
  const el = doc.createElement(tag)
  el.setAttribute('contenteditable', 'false')
  el.dataset.md = md
  return el
}

function block(node: Md, doc: Document, text: string): HTMLElement {
  const el = (tag: string) => doc.createElement(tag)
  const children = node.children ?? []
  if (node.type === 'paragraph' || node.type === 'heading') {
    const out = el(node.type === 'heading' ? `h${node.depth}` : 'p')
    line(children, out, text)
    return out
  }
  if (node.type === 'thematicBreak') return el('hr')
  if (node.type === 'blockquote') {
    const out = el('blockquote')
    out.append(...children.map((child) => block(child, doc, text)))
    return out
  }
  if (node.type === 'list') {
    const out = el(node.ordered ? 'ol' : 'ul')
    if (node.ordered && node.start != null && node.start !== 1) out.setAttribute('start', String(node.start))
    const numbers = writtenNumbers(node, text)
    for (const [i, item] of children.entries()) {
      const li = out.appendChild(el('li'))
      if (numbers) li.setAttribute('value', String(numbers[i]))
      if (item.checked != null) li.append(tick(doc, item.checked))
      const loose = (item.children ?? []).filter((child) => child.type === 'paragraph').length > 1
      for (const child of item.children ?? []) {
        if (child.type === 'paragraph' && !loose) line(child.children ?? [], li, text)
        else li.append(block(child, doc, text))
      }
    }
    return out
  }
  if (node.type === 'table') {
    const out = el('div')
    out.className = 'md-table'
    const table = out.appendChild(doc.createElement('table'))
    children.forEach((row, r) => {
      const tr = (r ? table.tBodies[0] ?? table.createTBody() : table.createTHead()).insertRow()
      row.children?.forEach((cell, c) => {
        const td = tr.appendChild(el(r ? 'td' : 'th'))
        if (node.align?.[c]) td.style.textAlign = node.align[c]
        line(cell.children ?? [], td, text)
      })
    })
    return out
  }
  if (node.type === 'footnoteDefinition' && children.length === 1 && children[0].type === 'paragraph') {
    const out = block(children[0], doc, text)
    const mark = piece(doc, 'span', `[^${node.label ?? node.identifier}]: `)
    mark.appendChild(el('sup')).textContent = `${node.label ?? node.identifier} `
    out.prepend(mark)
    return out
  }
  const fence = '`'.repeat(Math.max(3, ...(node.value?.match(/`+/g) ?? []).map((run) => run.length + 1)))
  const out = piece(doc, 'div',
    node.type === 'code' ? `${fence}${node.lang ?? ''}${node.meta ? ` ${node.meta}` : ''}\n${node.value}\n${fence}`
      : node.type === 'math' ? `$$\n${node.value}\n$$` : sourceOf(node, text))
  if (node.type === 'code' || node.type === 'math') out.dataset.draw = ''
  else out.hidden = true
  return out
}

export function tick(doc: Document, checked = false): HTMLInputElement {
  const box = doc.createElement('input')
  box.type = 'checkbox'
  box.checked = checked
  box.toggleAttribute('checked', checked)
  return box
}

/* ---------- page → Markdown ---------- */

interface Marks { bold?: boolean; italic?: boolean; gone?: boolean; code?: boolean; url?: string }
type Run = { text?: string; raw?: string; marks: Marks }

const BLOCKS = 'p,div,h1,h2,h3,h4,h5,h6,ul,ol,table,blockquote,pre,hr,section,article,header,footer,main,center,tr,li'
const isBlock = (node: Node): node is HTMLElement => node.nodeType === 1 && (node as HTMLElement).matches(BLOCKS)
const holdsBlocks = (node: Node) => node.nodeType === 1 && !(node as HTMLElement).matches(PIECE) && !!(node as HTMLElement).querySelector(BLOCKS)
const unseen = (node: Node) => node.nodeType === 8 || (node.nodeType === 1 && (node as HTMLElement).matches('style,script,meta,link,title,head,input,button,template,svg'))

function runsOf(nodes: Iterable<Node>, marks: Marks, out: Run[], brk: string) {
  for (const node of nodes) {
    if (node.nodeType === 3) {
      const text = node.nodeValue!.replace(/[\r\n\t]+/g, ' ').replace(/\u200b/g, '')
      if (text) out.push({ text, marks })
    } else if (node.nodeType !== 1 || unseen(node)) continue
    else {
      const el = node as HTMLElement
      const { fontWeight, fontStyle } = el.style
      if (el.matches(PIECE)) out.push({ raw: el.dataset.md!, marks })
      else if (el.matches('.katex,math')) out.push({ raw: `$$${mathSource(el)}$$`, marks: {} })
      else if (el.matches('sup,sub') && /^\d+$/.test(el.textContent!)) out.push({ text: el.textContent!.replace(/\d/g, (n) => (el.localName === 'sup' ? '⁰¹²³⁴⁵⁶⁷⁸⁹' : '₀₁₂₃₄₅₆₇₈₉')[+n]), marks })
      else if (/#.*-fnref-/.test(el.getAttribute('href') ?? '')) continue // the arrow from a note back to its place
      else if (el.localName === 'br') out.push({ raw: brk, marks: {} })
      else {
        const next = { ...marks }
        if (el.matches('b,strong') ? !/^(normal|400)$/.test(fontWeight) : /^(bold|[6-9]00)$/.test(fontWeight)) next.bold = true
        if (el.matches('i,em') || fontStyle === 'italic') next.italic = true
        if (el.matches('del,s,strike')) next.gone = true
        if (el.matches('code,kbd,samp,tt')) next.code = true
        const url = el.localName === 'a' ? el.dataset.url ?? el.getAttribute('href') : null
        if (url && (el.dataset.url || (OUTSIDE.test(url) && !url.startsWith(`${location.origin}/`)))) next.url = url
        // a paragraph in a cell or an item: a line of its own
        if (isBlock(el) && out.length) out.push({ raw: brk, marks: {} })
        runsOf(el.childNodes, next, out, brk)
      }
    }
  }
}

/** What Markdown could take for a sign of its own. An address stays as it is: a backslash would become a part of it. */
const SIGN = /(?:https?:\/\/|www\.)[^\s<]+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|[\\`*_~$]|<(?=[a-z/!?])|&(?=#?\w+;)|\[(?=[^\]]*\][([:])|^\[(?=[ x]\]\s)/gi
/** An address at the end takes a backslash along; two spaces break the line there. */
const ADDRESS = /(?<!\]\(\S*)(?:https?:\/\/|www\.)[^\s<]*$/i
const SIGNS: [keyof Marks, string][] = [['bold', '**'], ['italic', '*'], ['gone', '~~']]

/** `careful`: every sign that could mean something in Markdown is meant as a sign. */
function lineOf(nodes: Iterable<Node>, careful: boolean, { brk = '\\\n', cell = false } = {}): string {
  const runs: Run[] = []
  runsOf(nodes, {}, runs, brk)
  const empty = (run?: Run) => run?.raw === brk
  while (empty(runs.at(-1))) runs.pop()
  while (empty(runs[0])) runs.shift()
  let out = ''
  let open: string[] = []
  let space = ''
  /** At the start of a new line. */
  let fresh = false
  /** A mark next to a space is none: the space goes where the marks before it have closed and the next ones have not begun. */
  const switchTo = (next: string[]) => {
    let same = 0
    while (same < open.length && open[same] === next[same]) same++
    for (const mark of open.slice(same).reverse()) out += mark.startsWith('[') ? mark.slice(1) : mark
    out += space
    space = ''
    for (const mark of next.slice(same)) out += mark.startsWith('[') ? '[' : mark
    open = next
  }
  for (const { text, raw, marks } of runs) {
    const [, before, words, after] = raw === undefined ? /^(\s*)([\s\S]*?)(\s*)$/.exec(text!)! : ['', '', raw, '']
    if (!fresh) space += before
    if (!words) continue
    fresh = raw === brk
    if (fresh) space = ''
    const bare = marks.url && (marks.url === words || marks.url === `http://${words}` || marks.url === `mailto:${words}`)
    switchTo([
      ...SIGNS.filter(([key]) => marks[key]).map(([, sign]) => sign),
      ...(marks.url && !bare ? [`[](${/[\s()<>]/.test(marks.url) ? `<${marks.url.replace(/[<>\n]/g, encodeURIComponent)}>` : marks.url})`] : []),
    ])
    let shown = words
    if (raw !== undefined) shown = raw === '\\\n' && ADDRESS.test(out) ? '  \n' : raw
    else if (marks.code) {
      const ticks = '`'.repeat(Math.max(1, ...(words.match(/`+/g) ?? []).map((all) => all.length + 1)))
      const pad = /^`|`$/.test(words) ? ' ' : ''
      shown = ticks + pad + words + pad + ticks
    } else if (careful && !bare) shown = words.replace(SIGN, (found) => (found.length > 1 ? found : `\\${found}`))
    out += cell ? shown.replace(/(?<!\\)\|/g, '\\|') : shown
    space = after
  }
  space = ''
  switchTo([])
  out = out.trim()
  return careful && !cell ? out.replace(/^(\s*)(?=#{1,6}(?:\s|$)|[-+>=]|~~~)/gm, '$1\\').replace(/^(\s*\d+)(?=[.)](?:\s|$))/gm, '$1\\') : out
}

type Part = { md: string; kind: 'text' | 'list' | 'other' }
const join = (parts: Part[], item = false) => parts.map((part, i) => (i ? (item && parts[i - 1].kind === 'text' && part.kind === 'list' ? '\n' : '\n\n') : '') + part.md).join('')
const shift = (md: string, by: string) => md.replace(/\n(?=[^\n])/g, `\n${by}`)

function partsOf(nodes: Iterable<Node>, careful: boolean): Part[] {
  const parts: Part[] = []
  const add = (md: string, kind: Part['kind'] = 'text') => { if (md.trim()) parts.push({ md, kind }) }
  let loose: Node[] = []
  const flush = () => {
    if (loose.length) add(lineOf(loose, careful))
    loose = []
  }
  for (const node of nodes) {
    if (unseen(node)) continue
    const el = node as HTMLElement
    if (node.nodeType === 1 && el.matches(`div${PIECE}`)) {
      flush()
      add(el.dataset.md!, 'other')
    } else if (!isBlock(node) && !holdsBlocks(node)) loose.push(node)
    else {
      flush()
      const level = HEADING.exec(el.tagName)
      if (level && !holdsBlocks(el)) {
        const words = lineOf(el.childNodes, careful, { brk: ' ' })
        if (words) add(`${'#'.repeat(+level[1])} ${words}`, 'other')
      } else if (el.matches('ul,ol')) add(listOf(el, careful), 'list')
      else if (el.matches('table')) add(tableOf(el as HTMLTableElement, careful), 'other')
      else if (el.matches('blockquote')) {
        const inner = join(partsOf(el.childNodes, careful))
        if (inner) add(inner.replace(/^/gm, '> ').replace(/^> $/gm, '>'), 'other')
      }
      else if (el.matches('hr')) add('---', 'other')
      else if (el.matches('pre')) add(`\`\`\`\n${el.textContent!.replace(/\n$/, '')}\n\`\`\``, 'other')
      else parts.push(...partsOf(el.childNodes, careful))
    }
  }
  flush()
  return parts
}

function listOf(list: HTMLElement, careful: boolean): string {
  let number = Number(list.getAttribute('start') ?? 1)
  let last = NaN
  const items: string[] = []
  let loose = false
  let mark = ''
  for (const child of list.children) {
    if (child.matches('ul,ol')) { // some browsers put a deeper list beside its item
      const inner = listOf(child as HTMLElement, careful)
      if (items.length) items[items.length - 1] += shift(`\n${inner}`, ' '.repeat(mark.length))
      else items.push(inner)
      continue
    }
    const box = child.querySelector<HTMLInputElement>(':scope > input[type=checkbox], :scope > p > input[type=checkbox]')
    const parts = partsOf(child.childNodes, careful)
    if (!parts.length && !box) continue
    loose ||= parts.filter((part) => part.kind === 'text').length > 1
    const own = Number(child.getAttribute('value') ?? NaN)
    if (!Number.isNaN(own) && own !== last) number = own // a browser gives a new line the number of the one above
    last = own
    mark = list.localName === 'ol' ? `${number++}. ` : '- '
    items.push(mark + shift((box ? `[${box.checked ? 'x' : ' '}] ` : '') + join(parts, true), ' '.repeat(mark.length)))
  }
  return items.join(loose ? '\n\n' : '\n')
}

const SIDES: Record<string, string> = { left: ':---', center: ':---:', right: '---:' }

function tableOf(table: HTMLTableElement, careful: boolean): string {
  const rows = [...table.rows].map((row) => [...row.cells])
  const width = Math.max(0, ...rows.map((row) => row.length))
  if (!width) return ''
  const row = (cells: string[]) => `| ${Array.from({ length: width }, (_, i) => cells[i] ?? '').join(' | ')} |`
  const [head, ...rest] = rows.map((cells) => row(cells.map((cell) => lineOf(cell.childNodes, careful, { brk: '<br>', cell: true }))))
  return [head, row(Array.from({ length: width }, (_, i) => SIDES[rows[0][i]?.style.textAlign] ?? '---')), ...rest].join('\n')
}

/** The Markdown of anything on a page or from the clipboard. */
export const markdownOf = (nodes: Iterable<Node>, careful = false) => join(partsOf(nodes, careful))

const shownIn = (nodes: Node[]): string => nodes.map((node) => {
  if (node.nodeType === 3) return node.nodeValue!
  return node.nodeType !== 1 || (node as HTMLElement).matches(PIECE) ? '' : shownIn([...node.childNodes])
}).join('')

/** The nodes of a source whose letters stand on the page, in their order. */
function wordNodes(tree: Md): Md[] {
  if (tree.type === 'text' || tree.type === 'inlineCode') return [tree]
  return PIECES.has(tree.type) ? [] : (tree.children ?? []).flatMap(wordNodes)
}
/** The words of a text without its signs, for a line that quotes it. */
export function wordsIn(md: string): string {
  let end = 0
  return wordNodes(parser()(md)).map((node) => {
    const [from, to] = within(node)
    const apart = /[\n|]/.test(md.slice(end, from)) ? ' ' : ''
    end = to
    return apart + node.value!
  }).join('').replace(/\s+/g, ' ').trim()
}
/** Whether a text from the clipboard is written in Markdown, such as an answer from the button "Copy". */
export function isMarkdown(text: string): boolean {
  const signs = (node: Md): boolean => {
    if (node.type === 'code') return /^\s*(```|~~~)/.test(sourceOf(node, text))
    if (node.type === 'link') return sourceOf(node, text) !== wordsOf(node)
    return !/^(root|paragraph|text|break|html)$/.test(node.type) || !!node.children?.some(signs)
  }
  return signs(parser()(text))
}
const shownBy = (tree: Md) => wordNodes(tree).map((node) => node.value).join('')

/** What was written on the page, checked by reading it again: signs that would vanish are written as signs. */
function written(nodes: Node[], parse: Parse): string {
  const plain = markdownOf(nodes)
  if (!plain) return ''
  const copy = (without: string, by: (el: Element) => Iterable<Node>) => nodes.map((node) => {
    const own = node.cloneNode(true) as HTMLElement
    if (own.nodeType === 1) own.querySelectorAll(without).forEach((el) => el.replaceWith(...by(el)))
    return own
  })
  // a note or a named link means nothing without the rest of the text
  const alone = copy(`span${PIECE}:not([data-draw])`, () => [])
  const same = (careful: boolean) => letters(shownBy(parse(normalizeMath(markdownOf(alone, careful))))) === letters(shownIn(nodes))
  if (same(false)) return plain
  if (same(true)) return markdownOf(nodes, true)
  // marks that do not hold where they stand ("**(a)**b"): the words count
  return markdownOf(copy('b,strong,i,em,del,s,strike', (el) => [...el.childNodes]), true)
}

/* ---------- the page ---------- */

/** One block of the source with what it became on the page (one element, or several around a formula). */
interface Own { source: string; nodes: Node[]; plain: string; gap: string; next?: Own }
/** Where a block stands in the text of the page. */
interface Span { nodes: Node[]; from: number; to: number }

export class RichPage {
  private own = new Map<Node, Own>()
  private head = ''
  private spans: Span[] = []
  /** Pieces to be drawn as in the chat. */
  pieces: { el: HTMLElement; md: string }[] = []

  constructor(readonly root: HTMLElement, public parse: Parse) {}

  /** Puts the text on the page. */
  show(text: string) {
    const doc = this.root.ownerDocument
    this.root.replaceChildren()
    this.own.clear()
    const blocks = this.parse(text).children ?? []
    let before: Own | undefined
    // a note is one only together with its text further down
    const notes = blocks.filter((node) => /definition$/i.test(node.type)).map((node) => `\n\n${sourceOf(node, text)}`).join('')
    this.head = text.slice(0, blocks[0] ? within(blocks[0])[0] : 0)
    blocks.forEach((node, i) => {
      const source = sourceOf(node, text)
      const read = normalizeMath(source)
      const nodes = (read === source ? [node] : (this.parse(read + notes).children ?? []).filter((one) => within(one)[0] < read.length)).map((one) => block(one, doc, read === source ? text : read))
      if (!nodes.length) return
      this.root.append(...nodes)
      const own: Own = { source, nodes, plain: markdownOf(nodes), gap: text.slice(within(node)[1], blocks[i + 1] ? within(blocks[i + 1])[0] : text.length) }
      this.own.set(nodes[0], own)
      if (before) before.next = own
      before = own
    })
    // room to write behind something that takes no words
    if (!this.root.lastElementChild?.matches('p,h1,h2,h3,h4,h5,h6,ul,ol')) this.root.append(emptyLine(doc))
    this.pieces = [...this.root.querySelectorAll<HTMLElement>('[data-draw]')].map((el) => ({ el, md: el.dataset.md! }))
    this.read()
  }

  /** The text of the page. */
  read(): string {
    const nodes = [...this.root.childNodes]
    let out = this.head
    let last: Own | undefined
    this.spans = []
    const gap = () => { if (this.spans.length) out = `${out.trimEnd()}\n\n` }
    for (let i = 0; i < nodes.length; i++) {
      const own = this.own.get(nodes[i])
      const same = own && own.nodes.every((node, n) => nodes[i + n] === node) && markdownOf(own.nodes) === own.plain
      const mine = same ? own.nodes : [nodes[i]]
      const md = same ? own.source : written(mine, this.parse)
      if (!md) continue
      if (!same || !last || last.next !== own) gap()
      this.spans.push({ nodes: mine, from: out.length, to: out.length + md.length })
      out += md
      last = undefined
      if (same) {
        out += own.gap
        last = own
        i += own.nodes.length - 1
      }
    }
    return last && !last.next ? out : out.trimEnd()
  }

  /** The part of the text a selection on the page means; null: it is not on the page. */
  sourceOf(range: Range, text: string): [number, number] | null {
    if (!this.root.contains(range.commonAncestorContainer)) return null
    const at = (container: Node, offset: number, end: boolean) => this.place(container, offset, end, text)
    const [from, to] = [at(range.startContainer, range.startOffset, false), at(range.endContainer, range.endOffset, true)]
    if (range.collapsed || from >= to) return [from, from]
    return this.whole(from, to, text)
  }

  private spanAt(node: Node, offset: number): [Span | undefined, boolean] {
    let top = node
    if (node === this.root) top = node.childNodes[Math.min(offset, node.childNodes.length - 1)] ?? node
    while (top.parentNode && top.parentNode !== this.root) top = top.parentNode
    const span = this.spans.find((one) => one.nodes.includes(top))
    if (span) return [span, true]
    // an empty line: the end of what stands before it
    return [this.spans.findLast((one) => one.nodes[0].compareDocumentPosition(top) & 4), false]
  }

  private place(node: Node, offset: number, end: boolean, text: string): number {
    const [span, inside] = this.spanAt(node, offset)
    if (!span) return 0
    if (!inside) return span.to
    const range = node.ownerDocument!.createRange()
    range.setStartBefore(span.nodes[0])
    if (node === this.root && offset >= node.childNodes.length) return span.to
    range.setEnd(node, offset)
    let count = shownIn([...range.cloneContents().childNodes]).length
    const source = text.slice(span.from, span.to)
    if (normalizeMath(source) !== source) return end ? span.to : span.from
    const words = wordNodes(this.parse(source))
    for (const [i, one] of words.entries()) {
      const length = one.value!.length
      if (count < length || (count === length && (end || i === words.length - 1))) return span.from + within(one)[0] + inSource(one, source, count)
      count -= length
    }
    return end ? span.to : span.from
  }

  /** Marks that a selection cuts belong to it as a whole: "**bold" alone is no mark. */
  private whole(from: number, to: number, text: string): [number, number] {
    for (const span of this.spans) {
      if (span.to <= from || span.from >= to) continue
      const source = text.slice(span.from, span.to)
      if (normalizeMath(source) !== source) continue
      const visit = (node: Md) => {
        if (/^(strong|emphasis|delete|link|inlineCode)$/.test(node.type)) {
          const [start, end] = within(node).map((n) => n + span.from)
          if (from > start && from < end && to > end) from = start
          else if (to > start && to < end && from < start) to = end
        }
        node.children?.forEach(visit)
      }
      visit(this.parse(source))
    }
    return [from, to]
  }

  /** The place on the page for a part of the text. */
  rangeOf(from: number, to: number, text: string): Range | null {
    const find = (at: number, end: boolean): [Node, number] | null => {
      const span = this.spans.findLast((one) => (end ? one.from < at : one.from <= at)) ?? this.spans[0]
      if (!span) return null
      const source = text.slice(span.from, span.to)
      let count = 0
      if (normalizeMath(source) === source) {
        for (const one of wordNodes(this.parse(source))) {
          const [start, stop] = within(one)
          if (at - span.from >= stop) count += one.value!.length
          else {
            if (at - span.from > start) count += shownUpTo(one, source, at - span.from)
            break
          }
        }
      } else if (end) count = Infinity
      const texts: Text[] = []
      const collect = (node: Node) => {
        if (node.nodeType === 3) texts.push(node as Text)
        else if (node.nodeType === 1 && !(node as HTMLElement).matches(PIECE)) node.childNodes.forEach(collect)
      }
      span.nodes.forEach(collect)
      for (const [i, one] of texts.entries()) {
        if (count < one.length || (count === one.length && (end || i === texts.length - 1)) || (i === texts.length - 1)) return [one, Math.min(count, one.length)]
        count -= one.length
      }
      return [span.nodes[0], 0]
    }
    const [start, end] = [find(from, from === to), find(to, true)]
    if (!start || !end) return null
    const range = this.root.ownerDocument.createRange()
    range.setStart(...start)
    range.setEnd(...end)
    return range
  }
}

/** While a selection is copied, a drawn piece holds only its words: a formula is drawn with blocks, and a paragraph with blocks
 * in it falls apart where it is pasted. Gives back what puts the drawings back. */
export function undrawn(root: HTMLElement, range: Range): () => void {
  const back = [...root.querySelectorAll<HTMLElement>('[data-draw]')].filter((piece) => range.intersectsNode(piece)).map((piece) => {
    const el = piece.firstElementChild ?? piece // what React drew keeps its outer element, so it can take it away at any time
    const drawing = [...el.childNodes]
    const md = piece.dataset.md!
    const code = /^(`{3,}).*\n([\s\S]*)\n\1$/.exec(md)
    if (code) {
      el.replaceChildren(el.ownerDocument.createElement('pre'))
      el.firstChild!.textContent = code[2]
    } else el.textContent = md.replace(/^\$\$\s*|\s*\$\$$/g, '')
    return () => el.replaceChildren(...drawing)
  })
  return () => back.forEach((put) => put())
}

export function emptyLine(doc: Document): HTMLElement {
  const p = doc.createElement('p')
  p.append(doc.createElement('br'))
  return p
}

/** Behind how many signs of the source the first `count` letters of a node end ("\*" is one letter). */
function inSource(node: Md, source: string, count: number): number {
  const [start, end] = within(node)
  const raw = source.slice(start, end)
  const value = node.value!
  if (raw.length === value.length) return count
  let i = 0
  for (let n = 0; n <= count; n++) {
    while (i < raw.length && n < value.length && raw[i] !== value[n]) i++
    if (n < count) i++
  }
  return count === value.length && node.type === 'text' ? raw.length : i
}

function shownUpTo(node: Md, source: string, at: number): number {
  const length = node.value!.length
  let n = 0
  while (n < length && within(node)[0] + inSource(node, source, n + 1) <= at) n++
  return n
}
