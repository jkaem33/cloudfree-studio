/**
 * Split Markdown that is still being streamed into top-level blocks, so only the last block
 * has to be parsed again when the next tokens arrive. The finished blocks keep their exact
 * text and can be memoised.
 *
 * A cut is made only where it cannot change the meaning: at a blank line outside a code fence,
 * when the next line starts a fresh top-level block (not indented, not a list item, which could
 * continue a loose list). Answers with link or footnote definitions are not cut at all.
 * Joining the blocks gives back the input exactly. The finished answer is rendered from the
 * whole text in one piece anyway.
 */

const FENCE = /^ {0,3}(`{3,}|~{3,})/
const LIST_ITEM = /^(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)/
/** Link reference or footnote definition: it acts on the whole document, not one block. */
const DEFINITION = /^ {0,3}\[[^\]\n]+\]:/m

function isBlank(line: string): boolean {
  return line.trim() === ''
}

/** Can a new, independent block start with this line (after a blank line)? */
function startsFreshBlock(line: string): boolean {
  if (isBlank(line)) return false
  if (line[0] === ' ' || line[0] === '\t') return false // indented: continuation or code
  if (LIST_ITEM.test(line)) return false // could be the next item of a loose list
  return true
}

/**
 * The parser's time grows with the square of the marks in one paragraph and of the lines outside of code, and it calls
 * itself once for each level. Beyond these numbers the window would stand still, or run out of stack.
 */
const CHARS_MAX = 300_000, MARKS_MAX = 2_000, LINES_MAX = 20_000, CELLS_MAX = 50_000
/** 100 levels: marks in one line, or a list item that far to the right. */
const DEEP = /^(?:\s*(?:>|[-*+]\s|\d{1,9}[.)]\s)){100}|^(?: {2}|\t){100}\s*(?:[-*+]|\d{1,9}[.)])\s/
const MARK = /[*_~]+|[[\]]/g
const ITEM = /^\s*(?:[-*+]|\d{1,9}[.)])\s/
const DELIMITER = /^[\s|:-]+$/
const columnsOf = (row: string) => row.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).length

/** Is this too much to be shown with formatting? No answer of a model comes near it, but a text somebody made can. */
export function tooMuchMarkdown(text: string): boolean {
  if (text.length > CHARS_MAX) return true
  let fence = '', before = '', marks = 0, lines = 0, columns = 0, cells = 0
  for (const line of text.split('\n')) {
    const mark = FENCE.exec(line)?.[1] ?? ''
    if (fence) {
      if (mark.startsWith(fence) && line.trim() === mark) fence = ''
      continue
    }
    fence = mark
    const blank = isBlank(line)
    if (blank) columns = 0
    else if (!columns && line.includes('|') && line.includes('-') && DELIMITER.test(line) && columnsOf(line) === columnsOf(before)) columns = columnsOf(line)
    if (columns) cells += columns
    else lines++
    // a paragraph goes on over its lines; an item of a list and a row of a table stand alone
    if (blank || columns || ITEM.test(line)) marks = 0
    marks += line.match(MARK)?.length ?? 0
    if (marks > MARKS_MAX || lines > LINES_MAX || cells > CELLS_MAX || DEEP.test(line)) return true
    before = line
  }
  return false
}

export function splitMarkdownBlocks(text: string): string[] {
  if (!text) return []
  // [x]: url and [^1]: … resolve across blocks: parse such an answer in one piece
  if (DEFINITION.test(text)) return [text]
  const lines = text.split('\n')
  const blocks: string[] = []
  let start = 0 // index of the first line of the current block
  let fence: { char: string; len: number } | null = null
  let sawBlank = false
  let hasContent = false // the current block has a non-blank line

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    if (fence) {
      const m = FENCE.exec(line)
      if (m && m[1][0] === fence.char && m[1].length >= fence.len && line.trim() === m[1]) fence = null
      continue
    }
    if (isBlank(line)) {
      sawBlank = true
      continue
    }
    if (sawBlank && hasContent && startsFreshBlock(line)) {
      // lines start..i-1 (incl. the blank lines) form a finished block
      blocks.push(lines.slice(start, i).join('\n') + '\n')
      start = i
    }
    sawBlank = false
    hasContent = true
    const m = FENCE.exec(line)
    if (m) fence = { char: m[1][0], len: m[1].length }
  }
  blocks.push(lines.slice(start).join('\n'))
  return blocks
}
