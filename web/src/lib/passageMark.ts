/** Where a passage from a shared folder stands in the text of its file. The file can have changed since it was read:
    then nothing is marked, and the panel says so. */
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
  const own = filled(passage.text)
  const near = (passage.zeile ?? 1) - 1
  if (!own.length) return near < lines.length ? [near, near] : null
  const read = lines.map(plain)
  /** The next line that says something. */
  const after: string[] = []
  read.reduceRight((next, line, i) => { after[i] = next; return line || next }, '')
  /** A passage can begin in the middle of a line, and only its last line can be cut off at the end. */
  const starts = (part: string[]) => {
    const first = plain(part[0])
    const whole = part.length > 1 && first.length < HEAD
    const second = part.length > 1 ? head(part[1]) : ''
    let best = -1
    let follows = false
    read.forEach((line, i) => {
      if (whole ? !line.endsWith(first) : !line.includes(head(part[0]))) return
      const next = part.length > 1 && (line.includes(second) || after[i].includes(second))
      if (best < 0 || (next && !follows) || (next === follows && Math.abs(i - near) < Math.abs(best - near))) [best, follows] = [i, next]
    })
    return { at: best, follows }
  }
  const first = starts(own)
  // a part of a CSV file begins with the first row of the table, which stands elsewhere
  const top = read.findIndex(Boolean)
  const row = near > 0 && near < read.length && own.length > 1 && !read[near].includes(head(own[0])) && read[near].includes(head(own[1]))
  const table = own.length > 1 && near > 0 && first.at <= top && (row || (first.at === top && !first.follows))
  const part = table ? own.slice(1) : own
  const size = part.reduce((sum, line) => sum + head(line).length, 0)
  // its beginning can have changed; at least half of it has to be there
  for (let k = 0; k < part.length; k++) {
    const start = k || table ? starts(part.slice(k)).at : first.at
    if (start < 0) continue
    const most = Math.min(lines.length, start + 3 * linesOf(passage.text).length + 3)
    let end = start
    let there = head(part[k]).length
    for (const line of part.slice(k + 1).map(head)) {
      let i = end + 1
      while (i < most && !read[i].includes(line)) i++
      if (i < most) end = i
      else if (!read[end].includes(line)) continue
      there += line.length
    }
    if (2 * there >= size) return [start, end]
  }
  return null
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
