// @vitest-environment jsdom
import { afterEach, expect, it } from 'vitest'
import { freeName, LEARN_KEY, readCards, readQuestions, savedSets, storeSets, titleOf, type LearnSet } from './learn'

const q = (question: string, more: object = {}) => ({ question, correct: 'yes', wrong: ['no', 'maybe', 'never'], why: 'It says so.', ...more })
afterEach(() => localStorage.clear())

it('reads questions out of words, a fence and an answer that stops in the middle', () => {
  const answer = `Here you are:\n\`\`\`json\n${JSON.stringify({ questions: [q('One?'), q('Two {or "2"}?')] }).slice(0, -2)}, {"question": "Three?", "correct": "y`
  const got = readQuestions(answer, () => 0.3)
  expect(got.map((x) => x.question)).toEqual(['One?', 'Two {or "2"}?'])
  expect(got[0]).toEqual({ question: 'One?', options: ['no', 'yes', 'maybe', 'never'], right: 1, why: 'It says so.' })
})

it('puts the right answer in any place and keeps it right', () => {
  const answer = JSON.stringify([q('One?')])
  for (const r of [0, 0.26, 0.6, 0.999]) {
    const [x] = readQuestions(answer, () => r)
    expect(x.options[x.right]).toBe('yes')
    expect(x.options).toHaveLength(4)
  }
})

it('leaves out questions nobody could answer', () => {
  expect(readQuestions(JSON.stringify({ questions: [q('', {}), q('a', { wrong: [] }), q('b', { wrong: ['Yes', 'yes'] }), q('c', { correct: '' }), q('d', { wrong: 'no' }), q('e'), q('e')] })).map((x) => x.question)).toEqual(['e'])
  expect(readQuestions('no JSON here { } {"a": 1}')).toEqual([])
})

it('reads flash cards', () => {
  expect(readCards('{"cards": [{"front": "Deposit", "back": 3}, {"front": "", "back": "x"}, {"front": "Deposit", "back": "again"}]}')).toEqual([{ front: 'Deposit', back: '3' }])
})

it('gives the page only what it can draw of a set', () => {
  const bad = { toString: 1 }, question = { question: 'x', options: ['a', 'b'], right: 1 }
  localStorage.setItem(LEARN_KEY, JSON.stringify([
    { id: '1', name: 'Quiz', kind: 'quiz', date: bad, questions: [{ ...question, why: bad }], summary: bad },
    { id: '2', name: 'Summary', kind: 'summary', date: 'x', summary: 'Text', questions: 'none', cards: 3 },
    { id: '3', name: 'Quiz', kind: 'quiz', date: 'x', questions: [{ ...question, right: 'length' }] },
  ]))
  expect(savedSets()).toEqual([
    { id: '1', name: 'Quiz', kind: 'quiz', date: '', questions: [{ ...question, why: '' }] },
    { id: '2', name: 'Summary', kind: 'summary', date: 'x', summary: 'Text' },
  ])
})

it('keeps sets and skips damaged ones', () => {
  const good: LearnSet = { id: '1', name: 'Lease', kind: 'cards', date: 'x', cards: [{ front: 'a', back: 'b' }] }
  storeSets([good])
  expect(savedSets()).toEqual([good])
  localStorage.setItem(LEARN_KEY, JSON.stringify([good, null, { ...good, cards: [] }, { ...good, kind: 'quiz', questions: [{ question: 'x', options: ['a'], right: 4 }] }, { ...good, kind: 'other' }]))
  expect(savedSets()).toEqual([good])
  localStorage.setItem(LEARN_KEY, '{')
  expect(savedSets()).toEqual([])
  expect(freeName(' Lease ', [good])).toBe('Lease (2)')
  expect(titleOf('\n\n## The lease\nText')).toBe('The lease')
})
