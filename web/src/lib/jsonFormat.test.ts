import { expect, it } from 'vitest'
import { firstJson, formatJson } from './jsonFormat'

it('indents like JSON.stringify', () => {
  for (const value of [{ a: [1, { b: [] }, {}], 'c:,{': 'x"y\\', d: null }, [], 'text', 3, [[true]]])
    expect(formatJson(JSON.stringify(value)).text).toBe(JSON.stringify(value, null, 2))
})

it('keeps numbers, escapes and repeated keys as they are written, and names the repeated ones', () => {
  const { text, repeated } = formatJson('{"id":12345678901234567890,"price":1.10,"e":1E400,"u":"\\u00e4","id":2,"in":{"id":3}}')
  expect(text).toBe('{\n  "id": 12345678901234567890,\n  "price": 1.10,\n  "e": 1E400,\n  "u": "\\u00e4",\n  "id": 2,\n  "in": {\n    "id": 3\n  }\n}')
  expect(repeated).toEqual(['id'])
})

it('refuses text that is not JSON', () => {
  for (const text of ['{a:1}', '', '[1,]', '{"a":1} x']) expect(() => formatJson(text)).toThrow(SyntaxError)
})

it('finds the first complete JSON in an answer with text around it', () => {
  expect(firstJson('Here [you] go:\n```json\n{"notes": [60, 0], "a": "}"}\n```\nEnjoy {it}')).toBe('{"notes": [60, 0], "a": "}"}')
  expect(firstJson('[60,62] and [1]')).toBe('[60,62]')
  expect(() => firstJson('{"notes": [60, 6')).toThrow(SyntaxError)
})

it('keeps a very long value whole', () => {
  // WebKit lost everything after 1.2 million characters without an error, V8 gives up at about 20 million
  const long = JSON.stringify({ image: 'A'.repeat(20_000_000) + '\\"', b: '\\' })
  expect(formatJson(long).text.length).toBe(long.length + 9)
  expect(firstJson('x ' + long + ' y').length).toBe(long.length)
})
