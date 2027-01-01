/** Differences between two texts, line by line and inside a changed line word by word. */
export type Part = { text: string; changed: boolean }
export type Row =
  | { kind: 'same'; left: number; right: number; text: string }
  | { kind: 'removed'; left: number; text: string }
  | { kind: 'added'; right: number; text: string }
  | { kind: 'changed'; left: number; right: number; before: Part[]; after: Part[] }

type Step = { kind: 'same' | 'removed' | 'added'; a: number; b: number }

/** Steps for the words of all changed lines of a text together. Above it the rest is shown as whole lines. */
const WORD_STEPS = 30_000_000

/** Myers' shortest edit script. The work grows with the differences, not with the length. null: `work` was not enough. */
function script(a: string[], b: string[]): Step[]
function script(a: string[], b: string[], work: { left: number }): Step[] | null
function script(a: string[], b: string[], work = { left: Infinity }): Step[] | null {
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start++
  let end = 0
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++
  const n = a.length - start - end, m = b.length - start - end
  const middle: Step[] = []
  // Two texts with next to nothing in common: comparing on would only cost time and memory
  const limit = Math.min(n + m, 3000)
  // ends[k]: how far down the first text each diagonal k gets with d differences
  const trace: Int32Array[] = []
  const ends = new Int32Array(2 * limit + 3)
  let found = -1
  search: for (let d = 0; d <= limit; d++) {
    if (work.left < 0) return null
    trace.push(ends.slice(limit - d, limit + d + 3))
    for (let k = -d; k <= d; k += 2) {
      const at = limit + 1 + k
      let x = k === -d || (k !== d && ends[at - 1] < ends[at + 1]) ? ends[at + 1] : ends[at - 1] + 1
      const from = x
      while (x < n && x - k < m && a[start + x] === b[start + x - k]) x++
      work.left -= 1 + x - from
      ends[at] = x
      if (x >= n && x - k >= m) { found = d; break search }
    }
  }
  if (found < 0) {
    for (let i = 0; i < n; i++) middle.push({ kind: 'removed', a: start + i, b: start })
    for (let i = 0; i < m; i++) middle.push({ kind: 'added', a: start + n, b: start + i })
  } else {
    let x = n, y = m
    for (let d = found; d > 0; d--) {
      const before = trace[d], mid = d + 1, k = x - y
      const down = k === -d || (k !== d && before[mid + k - 1] < before[mid + k + 1])
      const from = down ? before[mid + k + 1] : before[mid + k - 1] + 1
      while (x > from) middle.push({ kind: 'same', a: start + --x, b: start + --y })
      if (down) middle.push({ kind: 'added', a: start + x, b: start + --y })
      else middle.push({ kind: 'removed', a: start + --x, b: start + y })
    }
    while (x > 0 && y > 0) middle.push({ kind: 'same', a: start + --x, b: start + --y })
    middle.reverse()
  }
  return [
    ...Array.from({ length: start }, (_, i): Step => ({ kind: 'same', a: i, b: i })),
    ...middle,
    ...Array.from({ length: end }, (_, i): Step => ({ kind: 'same', a: a.length - end + i, b: b.length - end + i })),
  ]
}

// an emoji of several signs is one word
const words = (line: string) => line.match(/\s+|[\p{L}\p{M}\p{N}_]+|[\p{Extended_Pictographic}\p{Emoji_Modifier}\p{Regional_Indicator}\p{M}\u200d]+|[^\s\p{L}\p{M}\p{N}_]\p{M}*/gu) ?? []

function inside(before: string, after: string, work: { left: number }): { before: Part[]; after: Part[]; alike: number } | null {
  const a = words(before), b = words(after), steps = script(a, b, work)
  if (!steps) return null
  const left: Part[] = [], right: Part[] = []
  const put = (parts: Part[], text: string, changed: boolean) => {
    const last = parts.at(-1)
    if (last?.changed === changed) last.text += text
    else parts.push({ text, changed })
  }
  let same = 0
  for (const step of steps) {
    if (step.kind !== 'added') put(left, a[step.a], step.kind === 'removed')
    if (step.kind !== 'removed') put(right, b[step.b], step.kind === 'added')
    if (step.kind === 'same') same += a[step.a].trim().length
  }
  const length = Math.max(before.replace(/\s/g, '').length, after.replace(/\s/g, '').length)
  return { before: left, after: right, alike: length ? same / length : 1 }
}

/** Only "\n" ends a line, as in `linesOf` (editBlocks.ts) and on the server: the numbers of a place have to mean the same lines there. */
const lines = (text: string) => (text ? text.split(/\r?\n/) : [])

/** Texts that are only looked at may also have the line ends of an old Mac. */
export const sameLineEnds = (text: string) => text.replace(/\r\n?/g, '\n')

export function diffLines(before: string, after: string): Row[] {
  const a = lines(before), b = lines(after)
  const rows: Row[] = []
  const steps = script(a, b), work = { left: WORD_STEPS }
  for (let i = 0; i < steps.length;) {
    if (steps[i].kind === 'same') {
      const { a: left, b: right } = steps[i++]
      rows.push({ kind: 'same', left: left + 1, right: right + 1, text: a[left] })
      continue
    }
    const removed: number[] = [], added: number[] = []
    for (; i < steps.length && steps[i].kind !== 'same'; i++) {
      if (steps[i].kind === 'removed') removed.push(steps[i].a)
      else added.push(steps[i].b)
    }
    // A removed and an added line in the same place that share much are one changed line
    let n = 0
    for (; n < removed.length && n < added.length; n++) {
      const parts = work.left < 0 ? null : inside(a[removed[n]], b[added[n]], work)
      if (!parts || parts.alike < 0.4) break
      rows.push({ kind: 'changed', left: removed[n] + 1, right: added[n] + 1, before: parts.before, after: parts.after })
    }
    for (const at of removed.slice(n)) rows.push({ kind: 'removed', left: at + 1, text: a[at] })
    for (const at of added.slice(n)) rows.push({ kind: 'added', right: at + 1, text: b[at] })
  }
  return rows
}

export interface DiffCount { added: number; removed: number; changed: number }
/** The end of the last line is no line of its own: a new file with three lines has three, as the server counts them (folder_agent.py). */
export function countDiff(rows: Row[]): DiffCount {
  const count = (kind: Row['kind']) => rows.filter(row => row.kind === kind).length
  const found = { added: count('added'), removed: count('removed'), changed: count('changed') }
  const old = rows.findLast(row => row.kind !== 'added'), now = rows.findLast(row => row.kind !== 'removed')
  const ends = (row?: Row) => !!row && row.kind !== 'changed' && !row.text
  if (found.added + found.removed + found.changed > 1 && ends(old) !== ends(now)) {
    if (now?.kind === 'added' && ends(now)) found.added--
    if (old?.kind === 'removed' && ends(old)) found.removed--
  }
  return found
}

/** The changed places, one for each run of differences: [from, to, new from, new to], lines counted from 0, the end is not part of it. */
export function placesOf(rows: Row[]): [number, number, number, number][] {
  const places: [number, number, number, number][] = []
  let left = 0, right = 0, open = false
  for (const row of rows) {
    if (row.kind === 'same') {
      left = row.left
      right = row.right
      open = false
      continue
    }
    if (!open) places.push([left, left, right, right])
    open = true
    const place = places.at(-1)!
    if (row.kind !== 'added') place[1] = left = row.left
    if (row.kind !== 'removed') place[3] = right = row.right
  }
  return places
}
