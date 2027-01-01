import { expect, it } from 'vitest'
import { countDiff, diffLines, sameLineEnds, type Row } from './diff'

const left = (rows: Row[]) => rows.flatMap(r => r.kind === 'added' ? [] : [r.kind === 'changed' ? r.before.map(p => p.text).join('') : r.text]).join('\n')
const right = (rows: Row[]) => rows.flatMap(r => r.kind === 'removed' ? [] : [r.kind === 'changed' ? r.after.map(p => p.text).join('') : r.text]).join('\n')

it('names added, removed and changed lines with their numbers', () => {
  const rows = diffLines('Title\nThe term is 14 days.\nOld line\nEnd', 'Title\nThe term is 30 days.\nEnd\nSigned')
  expect(rows).toEqual([
    { kind: 'same', left: 1, right: 1, text: 'Title' },
    { kind: 'changed', left: 2, right: 2,
      before: [{ text: 'The term is ', changed: false }, { text: '14', changed: true }, { text: ' days.', changed: false }],
      after: [{ text: 'The term is ', changed: false }, { text: '30', changed: true }, { text: ' days.', changed: false }] },
    { kind: 'removed', left: 3, text: 'Old line' },
    { kind: 'same', left: 4, right: 3, text: 'End' },
    { kind: 'added', right: 4, text: 'Signed' },
  ])
  expect(countDiff(rows)).toEqual({ added: 1, removed: 1, changed: 1 })
})

it('finds nothing in equal texts, also with other line ends, and handles empty ones', () => {
  expect(countDiff(diffLines('a\r\nb', 'a\nb'))).toEqual({ added: 0, removed: 0, changed: 0 })
  expect(diffLines('', '')).toEqual([])
  expect(countDiff(diffLines('', 'a\nb'))).toEqual({ added: 2, removed: 0, changed: 0 })
  // the end of the last line is no line, unless nothing else is different
  expect(countDiff(diffLines('', 'a\nb\n'))).toEqual({ added: 2, removed: 0, changed: 0 })
  expect(countDiff(diffLines('a\nb\n', ''))).toEqual({ added: 0, removed: 2, changed: 0 })
  expect(countDiff(diffLines('a\n', 'a\nb'))).toEqual({ added: 1, removed: 0, changed: 0 })
  expect(countDiff(diffLines('a', 'a\n'))).toEqual({ added: 1, removed: 0, changed: 0 })
  expect(countDiff(diffLines('x\na\n\n', 'y\na\n'))).toEqual({ added: 1, removed: 2, changed: 0 })
})

it('always contains both texts completely, with numbers in order', () => {
  let seed = 7
  const random = (n: number) => (seed = (seed * 48271) % 2147483647) % n
  for (let round = 0; round < 300; round++) {
    const text = () => Array.from({ length: random(12) + 1 }, () => ['a b c', 'a b d', 'x', 'y y', 'z'][random(5)]).join('\n')
    const a = text(), b = text(), rows = diffLines(a, b)
    expect(left(rows)).toBe(a)
    expect(right(rows)).toBe(b)
    expect(rows.flatMap(r => 'left' in r ? [r.left] : [])).toEqual(a.split('\n').map((_, i) => i + 1))
    expect(rows.flatMap(r => 'right' in r ? [r.right] : [])).toEqual(b.split('\n').map((_, i) => i + 1))
  }
})

it('finds the shortest way: one inserted line in a long text is one difference', () => {
  const a = Array.from({ length: 5000 }, (_, i) => 'line ' + i)
  const b = [...a.slice(0, 2500), 'new', ...a.slice(2500)]
  expect(countDiff(diffLines(a.join('\n'), b.join('\n')))).toEqual({ added: 1, removed: 0, changed: 0 })
})

it('compares words only as long as that is quick, then whole lines', () => {
  // as many differences in each line as the comparison takes, and just enough in common
  const line = (own: string) => ('.'.repeat(5) + own.repeat(7)).repeat(208)
  const a = Array.from({ length: 780 }, (_, i) => i + line('!')), b = Array.from({ length: 780 }, (_, i) => i + line('?'))
  const start = performance.now()
  const rows = diffLines(a.join('\n'), b.join('\n'))
  expect(performance.now() - start).toBeLessThan(5000)
  expect(left(rows)).toBe(a.join('\n'))
  expect(right(rows)).toBe(b.join('\n'))
  const count = countDiff(rows)
  expect(count.changed).toBeGreaterThan(0)
  expect(count.changed + count.removed).toBe(780)
  expect(count.removed).toBeGreaterThan(500)
  // a long document with a few words changed in each line still shows the words
  const lines = (word: string) => Array.from({ length: 5000 }, (_, i) => `Clause ${i}: the ${word} pays within ${i % 30} days after the letter of the ${word} came.`).join('\n')
  expect(countDiff(diffLines(lines('buyer'), lines('seller')))).toEqual({ added: 0, removed: 0, changed: 5000 })
})

it('stays quick with two large texts that share nothing', () => {
  const big = (word: string) => Array.from({ length: 20000 }, (_, i) => word + i).join('\n')
  const start = performance.now()
  const count = countDiff(diffLines(big('a'), big('b')))
  expect(count.removed + count.changed).toBe(20000)
  expect(performance.now() - start).toBeLessThan(5000)
})

it('keeps an emoji of several signs together', () => {
  const rows = diffLines('Hello 👨‍👩‍👧 ❤️ 1️⃣ all', 'Hello 👨‍👩‍👦 ❤️ 1️⃣ all')
  expect(rows).toMatchObject([{ kind: 'changed', after: [{ text: 'Hello ' }, { text: '👨‍👩‍👦', changed: true }, { text: ' ❤️ 1️⃣ all' }] }])
})

it('compares files with the line ends of an old Mac line by line when nothing has to be stored', () => {
  expect(countDiff(diffLines(sameLineEnds('a\rb\rc'), sameLineEnds('a\r\nB\r\nc')))).toMatchObject({ added: 1, removed: 1 })
})
