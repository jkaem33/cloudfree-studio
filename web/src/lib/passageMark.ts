/** Where a passage from a shared folder stands in the text of its file. The file can have changed since it was read. */
import type { KnowledgePassage } from '../api/types'

type Passage = Pick<KnowledgePassage, 'text' | 'zeile'>

/** Words as they are read: without the signs of Markdown and with single spaces. */
const plain = (text: string) => text.replace(/[*_`#>|[\]()~\\]/g, ' ').replace(/\s+/g, ' ').trim()
/** This much of a line is compared: the end of a passage can be cut off. */
const HEAD = 80
const head = (line: string) => plain(line).slice(0, HEAD).trimEnd()
const linesOf = (text: string) => text.split(/\r\n?|\n/)
const filled = (text: string) => linesOf(text).filter((line) => plain(line))

/** First and last line of the passage in `lines`, counted from 0. null: it is not there any more. */
export function passageLines(lines: string[], passage: Passage): [number, number] | null {
  let own = filled(passage.text)
  if (!own.length) return null
  // a part of a CSV file begins with the first row of the table, which stands elsewhere
  if (own.length > 1 && passage.zeile && passage.zeile > 1 && passage.zeile <= lines.length) {
    const line = plain(lines[passage.zeile - 1])
    if (!line.includes(head(own[0])) && line.includes(head(own[1]))) own = own.slice(1)
  }
  const [first, last] = [head(own[0]), head(own[own.length - 1])]
  const near = (passage.zeile ?? 1) - 1
  let start = -1
  lines.forEach((line, i) => {
    if (plain(line).includes(first) && (start < 0 || Math.abs(i - near) < Math.abs(start - near))) start = i
  })
  if (start < 0) return passage.zeile && passage.zeile <= lines.length ? [near, near] : null
  for (let end = start; end < Math.min(lines.length, start + 3 * linesOf(passage.text).length + 3); end++) {
    if (plain(lines[end]).includes(last) && end - start >= own.length - 1) return [start, end]
  }
  return [start, start]
}

/** The blocks of a laid out text that hold the passage, line by line. */
export function findPassage(box: HTMLElement, passage: Passage): HTMLElement[] {
  const blocks = [...box.querySelectorAll<HTMLElement>('h1, h2, h3, h4, h5, h6, p, li, pre, tr')]
    // nothing stands between the cells of a row
    .map((el) => ({ el, text: plain(el instanceof HTMLTableRowElement ? [...el.cells].map((cell) => cell.textContent).join(' ') : el.textContent ?? '') }))
  const found = new Set<HTMLElement>()
  let from = 0
  for (const line of filled(passage.text)) {
    const at = blocks.findIndex(({ text }, i) => i >= from && text.includes(head(line)))
    if (at < 0) continue
    from = at
    if (![...found].some((el) => el.contains(blocks[at].el))) found.add(blocks[at].el)
  }
  return [...found]
}
