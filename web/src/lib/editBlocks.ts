/**
 * Changes to a text as search/replace blocks: the model writes only the places it changes.
 * The same rules as `server/src/studio_server/text_edits.py`; both run the cases in `server/tests/edit_blocks.json`.
 * The error texts are for the model, so they are English.
 */

const START = /^\s*<{5,9} ?SEARCH\s*$/i
const MIDDLE = /^\s*={5,9}\s*$/
const END = /^\s*>{5,9} ?REPLACE\s*$/i

/** "=======" lines in one block: each one is a possible border, and trying many of them takes time and memory. */
const MARKS_MAX = 50

/** Why a change does not fit. The model reads it and tries again. */
export class EditError extends Error {}

/** (search, replace) for every "=======" line, because the file can contain such a line itself. The longest search text comes first. */
export type Block = { search: string[]; replace: string[] }[]

/** A changed place: lines of the old text and lines of the new one, counted from 0, the end is not part of it. */
export type Place = [from: number, to: number, newFrom: number, newTo: number]

export const linesOf = (text: string) => (text ? text.split('\n') : [])

/** The blocks in an answer; [] if there are none. */
export function parseBlocks(answer: string): Block[] {
  const blocks: Block[] = []
  let inside: string[] | null = null
  for (const line of answer.replace(/\r\n/g, '\n').split('\n')) {
    if (START.test(line)) {
      if (inside) throw new EditError("A block has no '>>>>>>> REPLACE' line at its end.")
      inside = []
    } else if (!inside) continue
    else if (END.test(line)) {
      const part = inside, marks = part.flatMap((text, i) => (MIDDLE.test(text) ? [i] : []))
      if (!marks.length) throw new EditError("A block has no '=======' line between the old and the new lines.")
      if (marks.length > MARKS_MAX) throw new EditError(`A block has more than ${MARKS_MAX} '=======' lines. Write several smaller blocks.`)
      blocks.push(marks.reverse().map(i => ({ search: part.slice(0, i), replace: part.slice(i + 1) })))
      inside = null
    } else inside.push(line)
  }
  if (inside) throw new EditError("The last block has no '>>>>>>> REPLACE' line at its end.")
  return blocks
}

function places(lines: string[], search: string[], key: (line: string) => string): number[] {
  const want = search.map(key), have = lines.map(key), found: number[] = []
  for (let i = 0; i + want.length <= have.length; i++) if (want.every((line, n) => have[i + n] === line)) found.push(i)
  return found
}

const indent = (line: string) => /^[ \t]*/.exec(line)![0]

/** `replace` with the indentation of the place that was found; null if the two do not differ evenly. */
function shifted(search: string[], found: string[], replace: string[]): string[] | null {
  const pairs = search.flatMap((line, i): [string, string][] => (line.trim() ? [[indent(line), indent(found[i])]] : []))
  if (pairs.every(([s, f]) => s === f)) return replace
  const [s, f] = pairs[0]
  if (f.endsWith(s)) {
    const extra = f.slice(0, f.length - s.length)
    if (pairs.every(([a, b]) => b === extra + a)) return replace.map(line => (line.trim() ? extra + line : line))
  }
  if (s.endsWith(f)) {
    const extra = s.slice(0, s.length - f.length)
    if (pairs.every(([a, b]) => a === extra + b) && replace.every(line => line.startsWith(extra) || !line.trim())) {
      return replace.map(line => (line.trim() ? line.slice(extra.length) : line))
    }
  }
  return null
}

/** Both without the empty lines the search text starts and ends with. */
function withoutEdges(search: string[], replace: string[]): [string[], string[]] {
  let before = search.findIndex(line => line.trim())
  let after = [...search].reverse().findIndex(line => line.trim())
  while (before && replace.length && !replace[0].trim()) {
    before--
    replace = replace.slice(1)
    search = search.slice(1)
  }
  while (after && replace.length && !replace.at(-1)!.trim()) {
    after--
    replace = replace.slice(0, -1)
    search = search.slice(0, -1)
  }
  return [search.slice(before, search.length - after), replace]
}

const where = (found: number[]) => found.slice(0, 5).map(i => i + 1).join(', ') + (found.length > 5 ? ' …' : '')

function applyOne(lines: string[], search: string[], replace: string[]): string[] {
  if (!search.some(line => line.trim())) throw new EditError('The SEARCH part is empty. Put the lines there that you want to change.')
  let several: number[] = []
  for (const key of [(line: string) => line, (line: string) => line.trimEnd(), null]) {
    let found: number[]
    if (key) {
      found = places(lines, search, key)
      if (found.length === 1) return [...lines.slice(0, found[0]), ...replace, ...lines.slice(found[0] + search.length)]
    } else {
      [search, replace] = withoutEdges(search, replace)
      found = places(lines, search, line => line.trim())
      if (found.length === 1) {
        const at = found[0], text = shifted(search, lines.slice(at, at + search.length), replace)
        if (text) return [...lines.slice(0, at), ...text, ...lines.slice(at + search.length)]
        found = []
      }
    }
    if (found.length > 1) {
      several = found
      break
    }
  }
  // part of one line
  if (!several.length && search.length === 1) {
    const hits = lines.flatMap((line, i) => (line.includes(search[0]) ? [i] : []))
    if (hits.length === 1 && lines[hits[0]].split(search[0]).length === 2) {
      const [before, after] = lines[hits[0]].split(search[0])
      return [...lines.slice(0, hits[0]), ...(before + replace.join('\n') + after).split('\n'), ...lines.slice(hits[0] + 1)]
    }
    several = hits
  }
  if (several.length) {
    throw new EditError(`The SEARCH part fits several places (lines ${where(several)}). Add the lines before or after it, so that it fits only one.`)
  }
  const first = search.find(line => line.trim())!.trim()
  const near = lines.flatMap((line, i) => (line.trim() === first ? [i] : []))
  const hint = near.length ? ` Its first line stands in line ${where(near)}, but the lines after it differ.` : ''
  throw new EditError(`The SEARCH part is not in the file: '${first.slice(0, 120)}'.${hint} Copy the lines exactly as they are in the file now.`)
}

/** The text with all changes, or an EditError and no change at all. */
export function applyBlocks(text: string, blocks: Block[]): string {
  let lines = linesOf(text)
  const problems: string[] = []
  blocks.forEach((block, n) => {
    let problem = ''
    for (const { search, replace } of block) {
      try {
        lines = applyOne(lines, search, replace)
        problem = ''
        break
      } catch (e) {
        if (!(e instanceof EditError)) throw e
        problem = e.message
      }
    }
    if (problem) problems.push(blocks.length > 1 ? `Block ${n + 1}: ${problem}` : problem)
  })
  if (problems.length) throw new EditError(problems.join('\n'))
  return lines.join('\n')
}

/** `after` without some of its changes: these places go back to the lines of `before`. */
export function leaveOut(before: string, after: string, places: Place[]): string {
  const old = linesOf(before), text = linesOf(after)
  let done = 0, doneNew = 0
  for (const [a, b, c, d] of places) {
    if (!(done <= a && a <= b && b <= old.length && doneNew <= c && c <= d && d <= text.length)) throw Error('place')
    done = b
    doneNew = d
  }
  for (const [a, b, c, d] of [...places].reverse()) text.splice(c, d - c, ...old.slice(a, b))
  return text.join('\n')
}
