import { describe, expect, it, vi } from 'vitest'
import { hidesText, plain } from './plainText'

describe('plain', () => {
  it('leaves ordinary text and emojis alone', () => {
    for (const text of ['Grüße, 1 < 2\n\tnext', '日本語 العربية', '❤️ 👩‍💻 👨‍👩‍👧 1️⃣ 🇩🇪 👍🏽 🏳️‍🌈', '⭐⭐ ⚡\ufe0f ✅\ufe0f 👍\ufe0f ™️ ❤️‍🔥 🏴\u{e0067}\u{e0062}\u{e0065}\u{e006e}\u{e0067}\u{e007f}', '#1 2024* ❤']) {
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
    expect(plain('/tmp/1\ufe0f2 #\ufe0f *\ufe0f')).toBe('/tmp/1\\ufe0f2 #\\ufe0f *\\ufe0f')
    expect(plain('1\u20e3 1\ufe0f\ufe0f\u20e3')).toBe('1\u20e3 1\\ufe0f\\ufe0f\u20e3')
    expect(plain('⭐\ufe0f\ufe0f ⚡\u200d⚡ 👍\ufe0f\u200d')).toBe('⭐\ufe0f\\ufe0f ⚡\\u200d⚡ 👍\ufe0f\\u200d')
    expect(plain('🏴\u{e0061}\u{e0062}')).toBe('🏴\\u{e0061}\\u{e0062}')
    expect(hidesText('a1\ufe0f')).toBe(true)
  })

  it('the same picture with and without a selector in one text is no accident', () => {
    expect(plain('⭐\ufe0f⭐⭐\ufe0f ⚡\ufe0f')).toBe('⭐\\ufe0f⭐⭐\\ufe0f ⚡\ufe0f')
    expect(hidesText('⭐\ufe0f⭐')).toBe(true)
  })

  it('reads a long text in no time', () => {
    const begin = Date.now()
    for (const part of ['1\ufe0f', '❤️', '👩\u200d', '12', 'a\u200b', '⭐\ufe0f⭐']) plain(part.repeat(200_000))
    expect(Date.now() - begin).toBeLessThan(10_000)
  }, 60_000)

  it('spells every one of them out where the browser has no list of emojis', async () => {
    const real = RegExp
    vi.stubGlobal('RegExp', function (source: string, flags?: string) {
      if (flags?.includes('v')) throw new SyntaxError('Invalid flags')
      return new real(source, flags)
    })
    vi.resetModules()
    const old = await import('./plainText')
    vi.unstubAllGlobals()
    expect(old.plain('👍🏽 1\ufe0f ❤\ufe0f a\u202eb')).toBe('👍🏽 1\\ufe0f ❤\\ufe0f a\\u202eb')
  })
})
