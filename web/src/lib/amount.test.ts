import { expect, it } from 'vitest'
import { pagesIn, wordRate, wordsIn } from './amount'

it('says in pages and words what the model counts in pieces of words', () => {
  expect([0, 400, 12_345, 65_536].map(pagesIn)).toEqual([1, 1, 25, 131])
  expect([0, 1, 12, 340, 3122].map(wordsIn)).toEqual([1, 1, 7, 200, 1900])
  expect([30, 42.5, 9.2].map(wordRate)).toEqual(['18', '26', '5.5'])
})
