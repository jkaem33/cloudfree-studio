import { expect, it } from 'vitest'
import { passageAt, passageFrom, passageRequest } from './passage'

const text = '# Title\n\nThe first sentence. The second one.\n'

it('takes whole words, and the whole text when nothing is marked', () => {
  const cut = (start: number, end: number) => text.slice(...passageAt(text, start, end))
  const at = text.indexOf('first')
  expect(cut(at + 2, at + 8)).toBe('first sentence')
  expect(cut(at + 8, at + 2)).toBe('first sentence')
  expect(cut(at - 1, at + 6)).toBe('first')
  expect(cut(3, 3)).toBe(text.trim())
  expect(cut(7, 9)).toBe(text.trim()) // only blank lines
})

it('marks the passage in its surroundings', () => {
  const at = text.indexOf('first')
  expect(passageRequest(text, at, at + 5)).toBe('# Title\n\nThe <passage>first</passage> sentence. The second one.\n')
})

it('takes only the new passage from the answer', () => {
  expect(passageFrom('  new words\n', 'old')).toBe('new words')
  expect(passageFrom('Here it is: <passage>new words</passage> Done.', 'old')).toBe('new words')
  expect(passageFrom('new words</passage>', 'old')).toBe('new words')
  expect(passageFrom('```markdown\nnew\n```', 'old')).toBe('new')
  expect(passageFrom('```js\nnew()\n```', '```js\nold()\n```')).toBe('```js\nnew()\n```')
})
