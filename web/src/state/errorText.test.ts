import { expect, it } from 'vitest'
import { errorText } from './studio'

it('never shows the words of the browser', () => {
  const full = new DOMException("Failed to execute 'setItem' on 'Storage'", 'QuotaExceededError')
  expect(errorText(full)).toContain('is full')
  let syntax: unknown
  try { JSON.parse('<html>') } catch (e) { syntax = e }
  expect(errorText(syntax)).toBe('Studio could not read the answer of its server. Try again.')
  expect(errorText(new TypeError('Load failed'))).toContain('Something went wrong')
  expect(errorText(new DOMException('The file could not be read', 'NotReadableError'))).toContain('Something went wrong')
  expect(errorText(new Error('This file is damaged.'))).toBe('This file is damaged.')
})
