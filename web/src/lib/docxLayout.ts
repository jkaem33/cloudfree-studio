import type { Section } from './docxTree'

/* The part of a Word page that needs measuring: tab stops, page ends and page numbers. It runs once in the frame, after
   the fonts are there. No text is changed, only cut in two where a page ends. */

export const LAYOUT_CSS = `:where(.docx td){padding:0 5.4pt}:where(.docx p div){display:inline-block}
section.docx>ol{margin:8pt 0 0;padding:4pt 0 0 16pt;background:linear-gradient(currentColor,currentColor) 0 0/144pt .5pt no-repeat}
section.docx>footer{align-content:end}
w-tab{display:inline-block;white-space:pre;tab-size:0}
w-tab[data-fill]{position:relative}w-tab[data-fill]::before{content:attr(data-fill);position:absolute;top:0;left:0;width:100%;overflow:hidden}w-tab.line::before{text-decoration:underline}
.docx-measure{text-align:left!important}.docx-measure *{white-space:pre!important}.docx-measure w-tab{width:0!important}
:where(p[class*="docx-num-"])::before{display:inline-block;min-width:var(--hang,0);text-indent:0;white-space:pre;tab-size:1}
.docx-rest{text-indent:0!important;margin-top:0!important}p.docx-rest::before{content:none!important;counter-increment:none!important}
.docx-cut,.docx-full>article:last-of-type>:last-child{margin-bottom:0!important}.docx-more>article:first-of-type>:first-child{margin-top:0!important}`

/** Header and footer of a section: on its first page, on even pages, on all others. */
export type Variant = { header?: HTMLElement; footer?: HTMLElement }
export interface Plan {
  sections: (Section & { variants?: { first: Variant; even: Variant; other: Variant } })[]
  evenAndOdd: boolean
  saved: boolean
  /** Distance of the standard tab stops, in points. */
  tab: number
}

const PX = 96 / 72
const MOST_PAGES = 5000
/** What a file may take of the page, so that a small one cannot fill the memory. */
export const LIMITS = {
  /** About 1,600 full pages. Headers and heading rows come again on every page. */
  nodes: 250_000,
  /** Characters of all pictures as `data:` addresses. */
  pictures: 200_000_000,
  /** The same, counted as often as they show: again costs no memory, only time (Safari: 2 s for these). */
  shown: 800_000_000,
  /** Pictures as list bullets: they stand in the styles, once for each level. */
  bullets: 1_000_000,
  fonts: 60_000_000,
}
const FILL: Record<string, string> = { dot: '.', middleDot: '·', hyphen: '-', underscore: '_', heavy: '_' }

export interface Stop { at: number; style: string; fill?: string }
/**
 * Width of each tab of one line and what it is filled with. `tabs` are measured with all tabs at zero: where each stands and how wide the text
 * behind it is, up to the next one. All in pixels from the left margin.
 */
export function tabWidths(tabs: { x: number; text: number }[], stops: Stop[], size: number, end: number): { width: number; fill?: string }[] {
  let shift = 0
  return tabs.map(({ x, text }) => {
    const here = x + shift
    // so far right that the line has wrapped before it: nobody knows where it stands
    if (here > end) return { width: size / 2 }
    const stop = stops.filter((s) => s.at > here + 0.5).sort((a, b) => a.at - b.at)[0] ?? ({ at: (Math.floor((here + 0.5) / size) + 1) * size, style: 'left' } as Stop)
    const back = /^(right|end|decimal)$/.test(stop.style) ? text : stop.style === 'center' ? text / 2 : 0
    const width = Math.max(0, stop.at - here - back)
    shift += width
    return { width, fill: stop.fill }
  })
}

/** Gives the tabs in these paragraphs their widths. */
export function setTabs(tabs: HTMLElement[], size: number) {
  const paragraphs = new Map<HTMLElement, { end: number; left: number }>()
  for (const tab of tabs) {
    const p = tab.closest('p')
    if (!p || paragraphs.has(p)) continue
    const left = parseFloat(getComputedStyle(p).marginLeft) || 0
    paragraphs.set(p, { left, end: left + p.getBoundingClientRect().width })
  }
  for (const p of paragraphs.keys()) p.classList.add('docx-measure')
  const found: [HTMLElement, { width: number; fill?: string }][] = []
  const wider: [HTMLElement, number][] = []
  for (const [p, { left, end }] of paragraphs) {
    const zero = p.getBoundingClientRect().left - left
    const style = getComputedStyle(p)
    const stops = (p.querySelector('w-tab')!.getAttribute('title') ?? '').split(';').filter(Boolean).map((s): Stop => {
      const [at, kind, leader] = s.split(' ')
      return { at: at.endsWith('%') ? (parseFloat(at) / 100) * end : parseFloat(at) * PX, style: kind, fill: FILL[leader] }
    })
    if (parseFloat(style.textIndent) < 0) stops.push({ at: left, style: 'left' })
    const marks = [...p.querySelectorAll<HTMLElement>('w-tab,br')]
    let line: { tab: HTMLElement; x: number; text: number }[] = []
    let over = 0
    const finish = () => {
      const widths = tabWidths(line, stops, size * PX, end)
      line.forEach(({ tab }, i) => found.push([tab, widths[i]]))
      const last = line.at(-1)
      if (last && last.x <= end) over = Math.max(over, last.x + last.text + widths.reduce((sum, { width }) => sum + width, 0) - end)
      line = []
    }
    marks.forEach((mark, i) => {
      if (mark.localName === 'br') return finish()
      const range = p.ownerDocument.createRange()
      range.setStartAfter(mark)
      if (marks[i + 1]) range.setEndBefore(marks[i + 1])
      else range.setEnd(p, p.childNodes.length)
      line.push({ tab: mark, x: mark.getBoundingClientRect().left - zero, text: range.getBoundingClientRect().width })
    })
    finish()
    // a stop at or behind the right margin: Word lets the text stand out, here it would wrap
    if (over > -1 && over < end) wider.push([p, parseFloat(style.marginRight) - over - 1])
  }
  for (const p of paragraphs.keys()) p.classList.remove('docx-measure')
  for (const [p, margin] of wider) p.style.marginRight = `${margin}px`
  for (const [tab, { width, fill }] of found) {
    tab.style.width = `${width}px`
    const char = fill ?? (tab.classList.contains('line') ? '\u00a0' : '')
    if (char) tab.dataset.fill = char.repeat(Math.min(500, Math.ceil(width)))
    tab.removeAttribute('title')
  }
}

const outer = (el: HTMLElement | null) => (el ? el.offsetHeight + parseFloat(getComputedStyle(el).marginBottom) : 0)
const part = (page: HTMLElement, name: string) => page.querySelector<HTMLElement>(`:scope>${name}`)
const isElement = (node: Node): node is HTMLElement => node.nodeType === 1
const below = (node: Node, limit: number) => isElement(node) && node.getBoundingClientRect().bottom > limit + 0.5

/** Cuts a paragraph between two lines, never leaving one line alone. Returns the part for the next page. */
function cutParagraph(p: HTMLElement, limit: number): HTMLElement | null {
  if (p.classList.contains('docx-lines')) return null
  const doc = p.ownerDocument
  const range = doc.createRange()
  const lines: { bottom: number; node: Node }[] = []
  const walker = doc.createTreeWalker(p, 5 /* elements and text */)
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (isElement(node) && !/^(img|svg|w-tab)$/.test(node.localName)) continue
    if (node.parentElement?.closest('svg')) continue
    range.selectNode(node)
    for (const r of isElement(node) ? [node.getBoundingClientRect()] : range.getClientRects()) {
      const last = lines.at(-1)
      if (!last || (r.top + r.bottom) / 2 > last.bottom) lines.push({ bottom: r.bottom, node })
      else last.bottom = Math.max(last.bottom, r.bottom)
    }
  }
  const fit = Math.min(lines.findIndex((l) => l.bottom > limit + 0.5), lines.length - 2)
  if (fit < 2) return null
  const { node } = lines[fit]
  if (isElement(node)) range.setStartBefore(node)
  else {
    const text = node as Text
    const above = lines[fit - 1].bottom
    const behind = (at: number) => {
      for (; at < text.length; at++) {
        range.setStart(text, at)
        range.setEnd(text, at + 1)
        const r = range.getClientRects()[0]
        if (r?.width) return (r.top + r.bottom) / 2 > above
      }
      return true
    }
    let low = 0
    let high = text.length
    while (low < high) {
      const mid = (low + high) >> 1
      if (behind(mid)) high = mid
      else low = mid + 1
    }
    if (/[\udc00-\udfff]/.test(text.data[low] ?? '')) low--
    range.setStart(text, low)
  }
  range.setEnd(p, p.childNodes.length)
  const tail = p.cloneNode(false) as HTMLElement
  tail.append(range.extractContents())
  tail.classList.add('docx-rest')
  p.classList.add('docx-cut')
  if (getComputedStyle(p).textAlign === 'justify' && !p.querySelector('br')) p.style.textAlignLast = 'justify'
  return tail
}

/** Cuts the cells of a row that is too high to move as a whole. */
function cutRow(row: HTMLTableRowElement, limit: number): HTMLTableRowElement | null {
  const tail = row.cloneNode(false) as HTMLTableRowElement
  let less = false
  for (const cell of row.cells) {
    const nodes = [...cell.childNodes]
    const at = nodes.findIndex((n) => below(n, limit))
    const next = cell.cloneNode(false) as HTMLElement
    tail.append(next)
    if (at < 0) continue
    const rest = cut(nodes[at], limit)
    next.append(rest ?? nodes[at], ...nodes.slice(at + 1))
    less ||= rest !== null || at > 0
  }
  if (less) {
    for (const cell of row.cells) cell.lastElementChild?.classList.add('docx-cut')
    row.style.height = tail.style.height = ''
    return tail
  }
  // nothing of it fits: it stays as it was
  ;[...row.cells].forEach((cell, i) => cell.append(...tail.cells[i].childNodes))
  return null
}

/** Cuts a table between two rows; its heading rows come again on the next page. */
function cutTable(table: HTMLTableElement, limit: number, height: number): HTMLElement | null {
  const rows = [...table.rows]
  const at = rows.findIndex((r) => below(r, limit))
  let heads = rows.findIndex((r) => !r.classList.contains('docx-head'))
  if (heads < 0 || (heads && rows[heads].getBoundingClientRect().top - rows[0].getBoundingClientRect().top > height / 3)) heads = 0
  if (at < 0) return null
  const wide = table.getBoundingClientRect().width
  const columns = [...table.querySelectorAll<HTMLElement>(':scope>colgroup>col')].map((c) => c.getBoundingClientRect().width)
  const rest = rows[at].getBoundingClientRect().height > height / 3 ? cutRow(rows[at], limit) : null
  if (!rest && at <= heads) return null
  const tail = table.cloneNode(false) as HTMLTableElement
  const group = table.querySelector(':scope>colgroup')
  if (columns.length && columns.every(Boolean)) {
    table.style.tableLayout = 'fixed'
    table.style.width = `${wide}px`
    group!.querySelectorAll('col').forEach((c, i) => { c.style.width = `${columns[i]}px` })
    tail.setAttribute('style', table.getAttribute('style')!)
  }
  if (group) tail.append(group.cloneNode(true))
  tail.append(...rows.slice(0, heads).map((r) => r.cloneNode(true)))
  if (rest) tail.append(rest)
  else {
    // a cell over several rows that is cut: its hidden stand-in below the cut takes over
    const column = (cell: HTMLTableCellElement) => {
      let n = 0
      for (let c = cell.previousElementSibling as HTMLTableCellElement | null; c; c = c.previousElementSibling as HTMLTableCellElement | null) n += c.colSpan
      return n
    }
    rows.slice(0, at).forEach((row, i) => {
      for (const cell of row.cells) {
        const over = i + cell.rowSpan - at
        if (cell.rowSpan < 2 || over < 1) continue
        cell.rowSpan -= over
        const next = [...rows[at].cells].find((c) => c.style.display === 'none' && column(c) === column(cell))
        if (!next) continue
        next.style.display = ''
        next.rowSpan = over
      }
    })
  }
  tail.append(...rows.slice(rest ? at + 1 : at))
  return tail
}

function cut(node: Node, limit: number, height = Infinity): HTMLElement | null {
  if (!isElement(node)) return null
  return node.localName === 'p' ? cutParagraph(node, limit) : node.localName === 'table' ? cutTable(node as HTMLTableElement, limit, height) : null
}

type Item = [article: HTMLElement, node: ChildNode]
/** On a page: `from` is the article of the file, `article` its piece on this page. */
interface Placed { from: HTMLElement; article: HTMLElement; node: ChildNode }

/** Takes off a page what does not fit on it. */
function takeOff(page: HTMLElement, placed: Placed[], height: number, notes: Map<Element, HTMLElement>): Item[] {
  let limit = page.getBoundingClientRect().top + height - parseFloat(getComputedStyle(page).paddingBottom) - Math.max(0, outer(part(page, 'footer')))
  const own = [...notes].filter(([ref]) => page.contains(ref) && !below(ref.nextElementSibling ?? ref, limit))
  if (own.length) {
    const last = own.at(-1)![1]
    const list = last.parentElement!
    limit -= last.getBoundingClientRect().bottom - list.getBoundingClientRect().top + parseFloat(getComputedStyle(list).marginTop)
  }
  const { article } = placed.at(-1)!
  const box = article.getBoundingClientRect()
  const columns = Number(getComputedStyle(article).columnCount) > 1
  if (columns) Object.assign(article.style, { height: `${Math.max(0, limit - box.top)}px`, columnFill: 'auto' })
  const at = placed.findIndex(({ article: a, node: n }) => (columns && a === article ? isElement(n) && n.getBoundingClientRect().right > box.right + 1 : below(n, limit)))
  if (at < 0) return []
  const tail = columns ? null : cut(placed[at].node, limit, height)
  let from = at
  if (tail) from++
  else {
    // a heading goes with what it is the heading of
    while (from && (placed[from - 1].node as HTMLElement).classList?.contains('docx-keep')) from--
    // something higher than a page stays, and the page grows
    from = from || at || 1
  }
  const off = placed.slice(from).map(({ from: a, node }): Item => [a, node])
  return tail ? [[placed[at].from, tail], ...off] : off
}

const pause = () => new Promise((done) => setTimeout(done))

/** A table wider than its page gets smaller letters and columns: what stands outside the page is lost to the reader. */
function fitTable(table: HTMLTableElement) {
  const page = table.closest('section')
  if (!page) return
  for (let round = 0; round < 4; round++) {
    const box = table.getBoundingClientRect()
    const edge = page.getBoundingClientRect().right
    // into the margin a table may go, as in Word
    if (box.right <= edge + 1) return
    const less = Math.max(0.3, (edge - parseFloat(getComputedStyle(page).paddingRight) - box.left) / box.width)
    if (!(less < 1)) return
    const parts = [...table.querySelectorAll<HTMLElement>('*')].map((el) => {
      const { fontSize, paddingLeft, paddingRight } = getComputedStyle(el)
      return { el, size: parseFloat(fontSize) * less, sides: el.localName === 'td' ? [paddingLeft, paddingRight].map((side) => parseFloat(side) * less) : null, wide: parseFloat(el.style.width) }
    })
    for (const { el, size, sides, wide } of parts) {
      el.style.fontSize = `${size}px`
      if (sides) Object.assign(el.style, { paddingLeft: `${sides[0]}px`, paddingRight: `${sides[1]}px` })
      if (wide && !el.style.width.endsWith('%')) el.style.width = el.style.width.replace(/^[\d.]+/, `${wide * less}`)
    }
    if (parseFloat(table.style.width) && !table.style.width.endsWith('%')) table.style.width = table.style.width.replace(/^[\d.]+/, (wide) => `${Number(wide) * less}`)
  }
}

/** Ends the pages of a Word file, gives headers and footers their places, and counts. */
export async function layOut(root: HTMLElement, plan: Plan) {
  const all = <T extends HTMLElement>(selector: string) => [...root.querySelectorAll<T>(selector)]
  const inBody = (el: HTMLElement) => !el.closest('header,footer')
  for (const table of all<HTMLTableElement>('article>table')) fitTable(table)
  setTabs(all('w-tab').filter(inBody), plan.tab)

  const pages: { page: HTMLElement; section: number; number: number }[] = []
  let section = -1
  let number = 0
  let since = performance.now()
  const breathe = async () => {
    if (performance.now() - since < 40) return
    if (root.getElementsByTagName('*').length > LIMITS.nodes) throw new Error('Word file with too many elements')
    await pause()
    since = performance.now()
  }
  for (const first of all('section.docx')) {
    await breathe()
    const articles = [...first.querySelectorAll<HTMLElement>(':scope>article')]
    // what stands before the first mark of a page still belongs to the section before
    const starts = articles.map((a) => a.querySelector(':scope>w-section') !== null)
    const add = (page: HTMLElement, begins: boolean) => {
      const props = plan.sections[section]
      number = begins && props?.pageNumber?.start != null ? props.pageNumber.start : number + 1
      pages.push({ page, section, number })
      const variants = props?.variants
      if (!variants) return
      const variant = begins && props.titlePage ? variants.first : plan.evenAndOdd && number % 2 === 0 ? variants.even : variants.other
      part(page, 'header')?.remove()
      part(page, 'footer')?.remove()
      if (variant.header) page.prepend(variant.header.cloneNode(true))
      if (variant.footer) page.append(variant.footer.cloneNode(true))
    }
    if (starts[0]) section++
    add(first, starts[0])
    section += starts.slice(1).filter(Boolean).length

    const height = parseFloat(getComputedStyle(first).minHeight)
    // where the file says its pages end, another font makes a page only a little longer
    const room = plan.saved && !first.querySelector('.docx-ends') ? height * 1.2 : height
    if (!(height > 0) || first.offsetHeight <= room + 1) continue
    const refs = [...first.querySelectorAll('article w-note')]
    const lists = [...first.querySelectorAll<HTMLElement>(':scope>ol')]
    const items = refs.length && lists[0]?.children.length === refs.length ? [...(lists.shift()!.children as HTMLCollectionOf<HTMLElement>)] : []
    const notes = new Map(items.map((li, i) => [refs[i], li]))
    const list = items[0]?.parentElement
    list?.remove()
    for (const end of lists) end.remove()
    const rest: Item[] = articles.flatMap((a) => [...a.childNodes].map((n): Item => [a, n])).reverse()
    for (const a of articles) a.remove()
    const header = part(first, 'header')?.cloneNode(true)
    const footer = part(first, 'footer')?.cloneNode(true)

    let page = first
    for (;;) {
      const foot = part(page, 'footer')
      const ol = list?.cloneNode(false) as HTMLElement | undefined
      const placed: Placed[] = []
      let from: HTMLElement | null = null
      let article: HTMLElement | null = null
      while (rest.length && page.offsetHeight <= height + 1) {
        for (const [a, node] of rest.splice(-24).reverse()) {
          if (a !== from) {
            article = a.cloneNode(false) as HTMLElement
            page.insertBefore(article, ol?.parentElement === page ? ol : foot)
            from = a
          }
          article!.append(node)
          placed.push({ from: a, article: article!, node })
          const own = ol && isElement(node) ? [...node.querySelectorAll('w-note')].flatMap((ref) => notes.get(ref) ?? []) : []
          if (own.length) {
            ol!.append(...own)
            if (!ol!.parentElement) page.insertBefore(ol!, foot)
          }
        }
      }
      if (page.offsetHeight > height + 1) {
        const off = takeOff(page, placed, height, notes)
        for (const [, node] of off) node.remove()
        rest.push(...off.reverse())
        for (const [ref, note] of notes) if (note.parentElement === ol && !page.contains(ref)) note.remove()
        if (ol && !ol.childElementCount) ol.remove()
      }
      for (const a of page.querySelectorAll(':scope>article')) if (!a.childNodes.length) a.remove()
      if (!rest.length || !placed.length || pages.length > MOST_PAGES) break
      page.classList.add('docx-full')
      const next = first.cloneNode(false) as HTMLElement
      next.classList.add('docx-more')
      if (header) next.append(header.cloneNode(true))
      if (footer) next.append(footer.cloneNode(true))
      page.after(next)
      page = next
      add(page, false)
      await breathe()
    }
    for (const end of lists) page.insertBefore(end, part(page, 'footer'))
  }

  let count = 0
  for (const { page, section: index, number: n } of pages) {
    const refs = page.querySelectorAll('article w-note')
    const list = part(page, 'ol') as HTMLOListElement | null
    if (refs.length && list) list.start = count + 1
    for (const ref of refs) if (ref.nextElementSibling) ref.nextElementSibling.textContent = `${++count}`
    for (const el of page.querySelectorAll('w-page')) {
      el.textContent = el.classList.contains('PAGE') ? pageNumber(n, plan.sections[index]?.pageNumber?.format)
        : `${el.classList.contains('NUMPAGES') ? pages.length : pages.filter((p) => p.section === index).length}`
    }
  }
  setTabs(all('w-tab').filter((tab) => !inBody(tab)), plan.tab)
}

export function pageNumber(n: number, format?: string | null): string {
  if (/roman/i.test(format ?? '') && n > 0 && n < 4000) {
    let out = ''
    for (const [value, sign] of [[1000, 'm'], [900, 'cm'], [500, 'd'], [400, 'cd'], [100, 'c'], [90, 'xc'], [50, 'l'], [40, 'xl'], [10, 'x'], [9, 'ix'], [5, 'v'], [4, 'iv'], [1, 'i']] as const)
      for (; n >= value; n -= value) out += sign
    return format === 'upperRoman' ? out.toUpperCase() : out
  }
  if (/letter/i.test(format ?? '') && n > 0) {
    // a to z, then aa to zz
    const out = String.fromCharCode(97 + ((n - 1) % 26)).repeat(Math.ceil(n / 26))
    return format === 'upperLetter' ? out.toUpperCase() : out
  }
  return format === 'numberInDash' ? `- ${n} -` : `${n}`
}
