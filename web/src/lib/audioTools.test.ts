import { expect, it } from 'vitest'
import { speechPieces } from './audioTools'

it('cuts a long text at the end of a sentence, and leaves nothing out', () => {
  const sentence = 'Studio reads version 4.0 aloud. '
  const long = sentence.repeat(300).trim()
  const pieces = speechPieces(long)
  expect(pieces.join('')).toBe(long)
  expect(pieces.length).toBe(3)
  for (const piece of pieces) {
    expect(piece.length).toBeLessThanOrEqual(4000)
    expect(piece.endsWith('aloud.')).toBe(true)
  }
  expect(speechPieces('Short.')).toEqual(['Short.'])
  expect(speechPieces('  \n ')).toEqual([])
  // without a full stop between two words, and without words anywhere
  expect(speechPieces('word '.repeat(1000)).map((p) => p.length)).toEqual([4000, 1000])
  expect(speechPieces('x'.repeat(9000)).map((p) => p.length)).toEqual([4000, 4000, 1000])
})
