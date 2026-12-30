import { describe, expect, it } from 'vitest'
import { hidesText, plain } from './plainText'

describe('plain', () => {
  it('leaves ordinary text and emojis alone', () => {
    for (const text of ['Grüße, 1 < 2\n\tnext', '日本語 العربية', '❤️ 👩‍💻 👨‍👩‍👧 1️⃣ 🇩🇪 👍🏽 🏳️‍🌈']) {
      expect(plain(text)).toBe(text)
      expect(hidesText(text)).toBe(false)
    }
  })

  it('spells out what turns, hides or fills', () => {
    expect(plain('a\u202eb')).toBe('a\\u202eb')
    expect(plain('a\u2028b\u2029c\u061cd\u00ade')).toBe('a\\u2028b\\u2029c\\u061cd\\u00ade')
    expect(plain('\u3164\u115f\u2800\ufeff')).toBe('\\u3164\\u115f\\u2800\\ufeff')
    expect(plain('\u{e0041}\u{e0100}')).toBe('\\u{e0041}\\u{e0100}')
    expect(plain('x\r\ny\u0085')).toBe('x\\u000d\ny\\u0085')
    expect(hidesText('a\u200bb')).toBe(true)
  })

  it('a selector or joiner without an emoji does not pass', () => {
    expect(plain('a\ufe0fb')).toBe('a\\ufe0fb')
    expect(plain('a\u200db')).toBe('a\\u200db')
    expect(plain('❤\ufe0f\ufe0f')).toBe('❤\ufe0f\\ufe0f')
    expect(plain('👩\u200d\u200d')).toBe('👩\\u200d\\u200d')
  })
})
