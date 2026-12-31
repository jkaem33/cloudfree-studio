/** What the buttons of the page do (see `richText.ts`). Each one changes the page and says where the cursor is then. */
import { emptyLine, tick } from './richText'

const LINES = 'p,h1,h2,h3,h4,h5,h6,div:not([data-md],.md-table)'

function caret(node: Node, offset = 0): Range {
  const range = node.ownerDocument!.createRange()
  range.setStart(node, offset)
  range.collapse(true)
  return range
}

const wordsBefore = (block: Node, range: Range) => {
  const part = range.cloneRange()
  part.setStart(block, 0)
  return part.toString()
}

/** The blocks a selection is in. A triple click ends at the start of the next paragraph and does not mean it. */
export function chosen(root: HTMLElement, range: Range): HTMLElement[] {
  // words a browser left without a paragraph
  for (const node of [...root.childNodes]) {
    if (node.nodeType !== 3) continue
    const p = root.ownerDocument.createElement('p')
    node.before(p)
    p.append(node)
  }
  const blocks = [...root.children].filter((el) => range.intersectsNode(el)) as HTMLElement[]
  const last = blocks.at(-1)
  if (blocks.length > 1 && last!.contains(range.endContainer) && !wordsBefore(last!, range).trim()) blocks.pop()
  return blocks
}

/** The selection without the start of the next paragraph. */
export function tidy(root: HTMLElement, range: Range): Range {
  if (range.collapsed) return range
  const last = chosen(root, range).at(-1)
  if (!last || last.contains(range.endContainer) || range.endContainer === root) return range
  const out = range.cloneRange()
  out.setEnd(last, last.childNodes.length)
  return out
}

/** Runs `change` with the selection kept: its words move along, a block of its own is looked up in what came for it. */
function keeping(range: Range, change: (came: Map<Node, Node>) => void): Range {
  const { startContainer, startOffset, endContainer, endOffset } = range
  const came = new Map<Node, Node>()
  change(came)
  const out = range.cloneRange()
  const at = (node: Node, offset: number): [Node, number] => {
    const now = came.get(node) ?? node
    return [now, Math.min(offset, now.nodeType === 3 ? (now as Text).length : now.childNodes.length)]
  }
  out.setStart(...at(startContainer, startOffset))
  out.setEnd(...at(endContainer, endOffset))
  return out
}

function swap(old: HTMLElement, tag: string, came: Map<Node, Node>): HTMLElement {
  const now = old.ownerDocument.createElement(tag)
  now.append(...old.childNodes)
  old.replaceWith(now)
  came.set(old, now)
  return now
}

/** `tag`: h1 to h6, or p for plain text. */
export function setLine(root: HTMLElement, range: Range, tag: string): Range {
  const blocks = chosen(root, range).filter((block) => block.matches(LINES))
  return keeping(range, (came) => blocks.forEach((block) => swap(block, tag, came)))
}

export function setList(root: HTMLElement, range: Range, kind: 'ul' | 'ol'): Range {
  const doc = root.ownerDocument
  const blocks = chosen(root, range).filter((block) => block.matches(`ul,ol,${LINES}`))
  if (!blocks.length) return range
  if (blocks.every((block) => block.localName === kind)) {
    return keeping(range, (came) => {
      for (const list of blocks) {
        const items = [...list.children]
        const picked = items.filter((item) => range.intersectsNode(item))
        const rest = items.slice(items.indexOf(picked.at(-1)!) + 1)
        const out: Node[] = []
        for (const item of picked) {
          item.querySelector(':scope > input[type=checkbox]')?.remove()
          const line = doc.createElement('p')
          while (item.firstChild && !(item.firstChild as HTMLElement).matches?.('p,ul,ol,div,table,blockquote')) line.append(item.firstChild)
          if (line.childNodes.length || !item.childNodes.length) out.push(line)
          came.set(item, line)
          out.push(...item.childNodes)
          item.remove()
        }
        const tail = rest.length ? [doc.createElement(kind)] : []
        tail[0]?.append(...rest)
        list.after(...out, ...tail)
        came.set(list, out[0])
        if (!list.children.length) list.remove()
      }
    })
  }
  return keeping(range, (came) => {
    const list = doc.createElement(kind)
    blocks[0].before(list)
    for (const block of blocks) {
      if (block.matches('ul,ol')) {
        list.append(...block.children)
        came.set(block, list)
        block.remove()
      } else {
        const item = list.appendChild(doc.createElement('li'))
        item.append(...block.childNodes)
        came.set(block, item)
        block.remove()
      }
    }
  })
}

/** Shift and Enter: a new line in the same paragraph. */
export function breakLine(range: Range): Range {
  const doc = range.startContainer.ownerDocument!
  const behind = (block: Element) => {
    const rest = range.cloneRange()
    rest.setEnd(block, block.childNodes.length)
    return rest.cloneContents()
  }
  const at = range.startContainer
  const link = (at.nodeType === 1 ? at as HTMLElement : at.parentElement)!.closest('a,code')
  if (link && !behind(link).textContent) range.setStartAfter(link) // the next line is no part of it
  const br = doc.createElement('br')
  range.insertNode(br)
  range.setStartAfter(br)
  const after = behind(br.parentElement!.closest('p,li,td,th,h1,h2,h3,h4,h5,h6,blockquote,div')!)
  after.querySelectorAll('ul,ol,p,div,table').forEach((inner) => inner.remove())
  // at the end of a paragraph the new line shows only with something on it
  if (!after.textContent && !after.querySelector('br,[data-md]')) br.after(doc.createElement('br'))
  return caret(br.parentNode!, [...br.parentNode!.childNodes].indexOf(br) + 1)
}

/** Enter in a list with boxes: the new item gets one too. */
export function tickNewItem(range: Range) {
  const item = (range.startContainer.nodeType === 1 ? range.startContainer as HTMLElement : range.startContainer.parentElement)?.closest('li')
  const box = ':scope > input[type=checkbox]'
  if (item?.previousElementSibling?.querySelector(box) && !item.querySelector(box)) item.prepend(tick(item.ownerDocument))
}

const cellAt = (range: Range) => {
  const at = range.startContainer
  return (at.nodeType === 1 ? at as HTMLElement : at.parentElement)?.closest<HTMLTableCellElement>('td,th') ?? null
}

function newCell(doc: Document, tag: 'td' | 'th', side = '') {
  const cell = doc.createElement(tag)
  cell.append(doc.createElement('br'))
  cell.style.textAlign = side
  return cell
}

export function addTable(root: HTMLElement, range: Range): Range {
  const doc = root.ownerDocument
  const box = doc.createElement('div')
  box.className = 'md-table'
  const table = box.appendChild(doc.createElement('table'))
  for (let r = 0; r < 3; r++) {
    const row = (r ? table.tBodies[0] ?? table.createTBody() : table.createTHead()).insertRow()
    for (let c = 0; c < 3; c++) row.append(newCell(doc, r ? 'td' : 'th'))
  }
  const at = chosen(root, range).at(-1)
  if (at) at.after(box)
  else root.append(box)
  if (at?.matches('p') && !at.textContent!.trim() && !at.querySelector('[data-md]')) at.remove()
  if (!box.nextElementSibling) box.after(emptyLine(doc))
  return caret(table.rows[0].cells[0])
}

export type TableStep = 'addRow' | 'addColumn' | 'dropRow' | 'dropColumn'

export function changeTable(range: Range, step: TableStep): Range {
  const cell = cellAt(range)
  const table = cell?.closest('table')
  if (!cell || !table) return range
  const doc = cell.ownerDocument
  const row = cell.parentElement as HTMLTableRowElement
  const column = cell.cellIndex
  if (step === 'addRow') {
    const next = doc.createElement('tr')
    next.append(...[...row.cells].map((one) => newCell(doc, 'td', one.style.textAlign)))
    if (row.parentElement === table.tHead) (table.tBodies[0] ?? table.createTBody()).prepend(next)
    else row.after(next)
    return caret(next.cells[column])
  }
  if (step === 'addColumn') {
    for (const one of table.rows) (one.cells[column] ?? one.cells[one.cells.length - 1]).after(newCell(doc, one.parentElement === table.tHead ? 'th' : 'td'))
    return caret(row.cells[column + 1])
  }
  if (step === 'dropRow') {
    if (row.parentElement === table.tHead) return range
    const next = (row.nextElementSibling ?? row.previousElementSibling ?? table.tHead?.rows[0]) as HTMLTableRowElement | undefined
    row.remove()
    if (next) return caret(next.cells[Math.min(column, next.cells.length - 1)])
  } else if (row.cells.length > 1) {
    for (const one of table.rows) one.cells[column]?.remove()
    return caret(row.cells[Math.min(column, row.cells.length - 1)])
  }
  const box = table.closest('.md-table') ?? table
  const line = emptyLine(doc)
  box.replaceWith(line)
  return caret(line)
}

/** The next cell for Tab and Enter; null: there is none that way. */
export function nextCell(range: Range, way: 'on' | 'back' | 'down'): Range | null {
  const cell = cellAt(range)
  const table = cell?.closest('table')
  if (!cell || !table) return null
  const cells = [...table.querySelectorAll<HTMLTableCellElement>('td,th')]
  const row = cell.parentElement as HTMLTableRowElement
  const next = way === 'down' ? table.rows[row.rowIndex + 1]?.cells[cell.cellIndex] : cells[cells.indexOf(cell) + (way === 'on' ? 1 : -1)]
  if (!next) return null
  const out = next.ownerDocument.createRange()
  out.selectNodeContents(next)
  if (way === 'down' || !next.textContent) out.collapse(!next.textContent)
  return out
}

/** Backspace or Delete next to something without words (a chart, code, a line) takes that away and nothing else; a table is
 * entered. null: nothing like it stands there. */
export function eraseBeside(root: HTMLElement, range: Range, back: boolean): Range | null {
  const block = chosen(root, range)[0]
  if (!range.collapsed || !block?.matches('p,h1,h2,h3,h4,h5,h6')) return null
  const part = range.cloneRange()
  if (back) part.setStart(block, 0)
  else part.setEnd(block, block.childNodes.length)
  const between = part.cloneContents()
  if (between.textContent || between.querySelector('[data-md]')) return null
  const beside = back ? block.previousElementSibling : block.nextElementSibling
  if (beside?.matches('div[data-md],hr')) {
    beside.remove()
    return range
  }
  const cells = beside?.matches('.md-table') ? [...beside.querySelectorAll('td,th')] : []
  const cell = cells.at(back ? -1 : 0)
  return cell ? caret(cell, back ? cell.childNodes.length : 0) : null
}

/** What the buttons show for the place of the cursor. */
export interface Look { line: string; bold: boolean; italic: boolean; list: 'ul' | 'ol' | null; table: boolean; head: boolean }

export function lookAt(root: HTMLElement, range: Range): Look {
  const at = range.startContainer
  const el = at.nodeType === 1 ? at as HTMLElement : at.parentElement!
  const near = (what: string) => {
    const found = el.closest<HTMLElement>(what)
    return found && root.contains(found) && found !== root ? found : null
  }
  const line = near('h1,h2,h3,h4,h5,h6')
  return {
    line: line?.localName ?? 'p',
    bold: !line && !!near('b,strong'),
    italic: !!near('i,em'),
    list: (near('ul,ol')?.localName ?? null) as Look['list'],
    table: !!near('table'),
    head: !!near('thead'),
  }
}
