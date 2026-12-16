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
