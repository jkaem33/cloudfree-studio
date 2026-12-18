import { describe, expect, it } from 'vitest'
import { meterFromMessages, meterLevel, meterPercent, meterShare, parseContext, parseMeter } from './meter'

const ctx = (tokens: number | null) => ({ tokens, limit: 65536, warn_at: 49152 })

describe('meter level and share', () => {
  it('follows warn_at and the limit', () => {
    expect(meterLevel(null)).toBe('none')
    expect(meterLevel(ctx(null))).toBe('none')
    expect(meterLevel(ctx(1000))).toBe('ok')
    expect(meterLevel(ctx(49152))).toBe('warn')
    expect(meterLevel(ctx(65536))).toBe('full')
    expect(meterLevel({ tokens: 10, limit: 0, warn_at: 0 })).toBe('none')
  })

  it('caps the bar, not the percent', () => {
    expect(meterShare(ctx(32768))).toBe(0.5)
    expect(meterShare(ctx(70000))).toBe(1)
    expect(meterPercent(ctx(70000))).toBe(107)
    expect(meterPercent(ctx(null))).toBe(0)
  })
})

describe('meterFromMessages', () => {
  it('sums the answers and takes the last one', () => {
    const m = meterFromMessages([
      { role: 'user' },
      { role: 'assistant', stats: { tokens: 100, tokens_per_second: 50, seconds: 2, first_token_seconds: 0.4 }, created_at: 'a' },
      { role: 'user' },
      { role: 'assistant', stats: { tokens: 30, tokens_per_second: 40, seconds: 0.75, thinking_seconds: 3 }, created_at: 'b' },
      // still being written: not counted
      { role: 'assistant', pending: true, stats: { tokens: 1, seconds: 1 } },
      // no stats (error): not counted
      { role: 'assistant', stats: null },
    ])
    expect(m.answers).toBe(2)
    expect(m.total_seconds).toBe(2.75)
    expect(m.last).toEqual({ tokens_per_second: 40, seconds: 0.75, first_token_seconds: null, tokens: 30, thinking_seconds: 3, at: 'b' })
  })

  it('is empty without answers', () => {
    expect(meterFromMessages([])).toEqual({ last: null, total_seconds: 0, answers: 0 })
  })
})

describe('parsing what the server sends', () => {
  it('accepts the contract shape and refuses garbage', () => {
    expect(parseContext({ tokens: null, limit: 8192, warn_at: 6144 })).toEqual({ tokens: null, limit: 8192, warn_at: 6144 })
    expect(parseContext({ tokens: 5, limit: 8192, warn_at: 6144, estimated: true })?.estimated).toBe(true)
    expect(parseContext({ tokens: 5 })).toBeNull()
    expect(parseContext('x')).toBeNull()
    expect(parseMeter({ last: null, total_seconds: 0, answers: 0 })).toEqual({ last: null, total_seconds: 0, answers: 0 })
    expect(parseMeter({ last: { tokens_per_second: 'fast' }, total_seconds: 1, answers: 1 })?.last?.tokens_per_second).toBe(0)
    expect(parseMeter(null)).toBeNull()
  })
})
