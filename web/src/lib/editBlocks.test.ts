import { describe, expect, it } from 'vitest'
import cases from '../../../server/tests/edit_blocks.json'
import { applyBlocks, leaveOut, linesOf, parseBlocks, type Place } from './editBlocks'
import { diffLines, placesOf } from './diff'

interface Case { name: string; text: string; answer: string; result?: string | null; error?: string }

describe('search/replace blocks, the same cases as on the server', () => {
  for (const one of cases.blocks as Case[]) {
    it(one.name, () => {
      if (one.error) expect(() => applyBlocks(one.text, parseBlocks(one.answer))).toThrow(one.error)
      else if (one.result === null) expect(parseBlocks(one.answer)).toEqual([])
      else expect(applyBlocks(one.text, parseBlocks(one.answer))).toBe(one.result)
    })
  }
  for (const one of cases.leave_out as { before: string; after: string; places: Place[]; result: string | null }[]) {
    it(`leaves out ${JSON.stringify(one.places)}`, () => {
      if (one.result === null) expect(() => leaveOut(one.before, one.after, one.places)).toThrow()
      else expect(leaveOut(one.before, one.after, one.places)).toBe(one.result)
    })
  }
})

describe('only a line feed ends a line, in the difference as on the server', () => {
  for (const { text, count } of cases.lines) {
    it(JSON.stringify(text), () => {
      expect(linesOf(text)).toHaveLength(count)
      expect(diffLines(text, text)).toHaveLength(count)
      // a change below it keeps its number, so leaving it out takes exactly this one back
      const before = `${text}\nsame\nold\nsame\nold`, after = `new\n${text}\nsame\nNEW\nsame\nNEW`
      const places = placesOf(diffLines(before, after))
      expect(places.map(([from]) => from)).toEqual(text ? [0, count + 1, count + 3] : [0, 2, 4])
      expect(leaveOut(before, after, [places[1]])).toBe(`new\n${text}\nsame\nold\nsame\nNEW`)
    })
  }
})

describe('the places of a difference', () => {
  it('match the lines, and leaving out all of them gives the old text', () => {
    const before = 'a\nb\nc\nd\ne\n', after = 'new\na\nB\nd\ne\nf\ng\n'
    const places = placesOf(diffLines(before, after))
    expect(places).toEqual([[0, 0, 0, 1], [1, 3, 2, 3], [5, 5, 5, 7]])
    expect(leaveOut(before, after, places)).toBe(before)
    expect(leaveOut(before, after, [places[1]])).toBe('new\na\nb\nc\nd\ne\nf\ng\n')
  })
  it('work for a new and an emptied text', () => {
    for (const [before, after] of [['', 'a\nb\n'], ['a\nb', ''], ['a', 'b'], ['a\r\nb', 'a\nc']]) {
      const places = placesOf(diffLines(before, after))
      expect(leaveOut(before.replace(/\r/g, ''), after, places)).toBe(before.replace(/\r/g, ''))
      expect(leaveOut(before.replace(/\r/g, ''), after, [])).toBe(after)
    }
  })
})
