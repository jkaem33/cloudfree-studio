// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  CHAT_GROUPS,
  approx,
  clock,
  chatDate,
  chatGroup,
  chatGroupId,
  duration,
  integer,
  progressLine,
  remainingLine,
  roughly,
  type JobProgress,
} from '../lib/format'
import {
  DEFAULT_LANG,
  firstLang,
  formatDate,
  formatList,
  formatNumber,
  formatRelativeTime,
  getLang,
  hasKey,
  interpolate,
  isLang,
  plural,
  setLang,
  subscribeLang,
  t,
  tDynamic,
  translate,
} from '.'
import { DICTIONARIES } from './dictionaries'

afterEach(() => setLang('en', { persist: false }))

describe('i18n core', () => {
  it('defaults to English', () => {
    expect(DEFAULT_LANG).toBe('en')
    expect(getLang()).toBe('en')
    expect(t('common.action.cancel')).toBe('Cancel')
  })

  it('switches language and notifies subscribers', () => {
    const fn = vi.fn()
    const off = subscribeLang(fn)
    setLang('de', { persist: false })
    expect(getLang()).toBe('de')
    expect(t('common.action.cancel')).toBe('Abbrechen')
    expect(fn).toHaveBeenCalledTimes(1)
    setLang('de', { persist: false })
    expect(fn).toHaveBeenCalledTimes(1)
    off()
    setLang('en', { persist: false })
    expect(fn).toHaveBeenCalledTimes(1)
  })

  it('starts with the language of this Studio, and in a new one also with that of a German browser', () => {
    const html = document.documentElement
    const browser = vi.spyOn(navigator, 'language', 'get')
    html.lang = 'de'
    browser.mockReturnValue('fr-FR')
    expect(firstLang()).toBe('de')
    html.lang = 'en'
    browser.mockReturnValue('de-DE')
    expect(firstLang()).toBe('en') // an installation from before stays as it is
    html.dataset.langAuto = ''
    expect(firstLang()).toBe('de')
    browser.mockReturnValue('en-GB')
    expect(firstLang()).toBe('en')
    delete html.dataset.langAuto
  })

  it('ignores unknown languages', () => {
    expect(isLang('fr')).toBe(false)
    setLang('fr' as never, { persist: false })
    expect(getLang()).toBe('en')
  })

  it('interpolates variables and formats numbers for the language', () => {
    expect(t('common.error.generic', { status: '409' })).toBe('That did not work (409). Try again.')
    expect(interpolate('{a} and {b}', { a: 'x' })).toBe('x and {b}')
    expect(interpolate('{n} images', { n: 1234.5 }, 'en')).toBe('1,234.5 images')
    expect(interpolate('{n} Bilder', { n: 1234.5 }, 'de')).toBe('1.234,5 Bilder')
  })

  it('chooses plural forms, with zero as an override', () => {
    expect(t('common.count.images', { count: 0 })).toBe('No images')
    expect(t('common.count.images', { count: 1 })).toBe('1 image')
    expect(t('common.count.images', { count: 2500 })).toBe('2,500 images')
    setLang('de', { persist: false })
    expect(t('common.count.images', { count: 1 })).toBe('1 Bild')
    expect(t('common.count.images', { count: 3 })).toBe('3 Bilder')
    // no zero form: "other" applies
    expect(t('common.count.hours', { count: 0 })).toBe('0 Stunden')
    expect(plural(1, { one: 'a', other: 'b' }, 'en')).toBe('a')
    expect(plural(5, { one: 'a', few: 'f', other: 'b' }, 'en')).toBe('b')
  })

  it('falls back to English, then to the key, for missing texts', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const dicts = { en: { a: { b: 'English {x}' }, only: 'Only en' }, de: { a: { b: 'Deutsch {x}' } } }
    expect(translate(dicts, 'de', 'a.b', { x: 1 })).toBe('Deutsch 1')
    expect(translate(dicts, 'de', 'only')).toBe('Only en')
    expect(translate(dicts, 'de', 'nope.key')).toBe('nope.key')
    expect(translate(dicts, 'en', 'a')).toBe('a') // a group is not a text
    expect(warn).toHaveBeenCalled()
    warn.mockRestore()
  })

  it('translates runtime keys only when they exist', () => {
    expect(hasKey('format.size.quer')).toBe(true)
    expect(hasKey('format.size.nope')).toBe(false)
    expect(tDynamic('format.size.quer')).toBe('Landscape')
    expect(tDynamic('format.size.nope', undefined, 'nope')).toBe('nope')
  })

  it('formats dates, relative times, numbers and lists per language', () => {
    const d = new Date(2026, 11, 17, 14, 5)
    expect(formatDate(d, undefined, 'en')).toBe('Dec 17, 2026')
    expect(formatDate(d, undefined, 'de')).toBe('17. Dez. 2026')
    expect(formatDate('not a date')).toBe('')
    const now = d.getTime()
    expect(formatRelativeTime(now - 5 * 60_000, now, 'en')).toBe('5 minutes ago')
    expect(formatRelativeTime(now - 5 * 60_000, now, 'de')).toBe('vor 5 Minuten')
    expect(formatRelativeTime(now - 86_400_000, now, 'en')).toBe('yesterday')
    expect(formatRelativeTime(now + 2 * 3600_000, now, 'de')).toBe('in 2 Stunden')
    expect(formatNumber(0.5, { style: 'percent' }, 'de')).toBe('50\u00a0%')
    expect(formatList(['a', 'b', 'c'], 'conjunction', 'en')).toBe('a, b, and c')
    expect(formatList(['a', 'b', 'c'], 'conjunction', 'de')).toBe('a, b und c')
  })
})

/** Collect every leaf path of a dictionary, for the parity check. */
function leaves(node: unknown, prefix = ''): string[] {
  if (typeof node === 'string') return [prefix]
  if (node && typeof node === 'object' && typeof (node as { other?: unknown }).other === 'string') return [prefix]
  return Object.entries(node as Record<string, unknown>).flatMap(([k, v]) => leaves(v, prefix ? `${prefix}.${k}` : k))
}

describe('dictionaries', () => {
  it('German has exactly the English keys', () => {
    expect(leaves(DICTIONARIES.de).sort()).toEqual(leaves(DICTIONARIES.en).sort())
  })
  it('placeholders match between languages', () => {
    const vars = (s: unknown) => [...JSON.stringify(s).matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
    for (const key of leaves(DICTIONARIES.en)) {
      const get = (d: unknown) => key.split('.').reduce((n, p) => (n as Record<string, unknown>)[p], d)
      expect(vars(get(DICTIONARIES.de)), key).toEqual(vars(get(DICTIONARIES.en)))
    }
  })
})

describe('format.ts follows the language', () => {
  const p: JobProgress = { kind: 'steps', progress: 0.5, step: 4, steps: 8, remaining: 62, estimated: true, overdue: false }

  it('English', () => {
    expect(progressLine(p)).toBe('Step 4 of 8')
    expect(remainingLine(p)).toBe('~1:02 left')
    expect(approx(3900)).toBe('1 h 5 min')
    expect(approx(8 * 3600 + 40)).toBe('8 h 1 min')
    expect(approx(9 * 3600)).toBe('9 h')
    expect([400, 1500, 7300, 31000].map(roughly)).toEqual(['7 min', '25 min', '2 h', '9 h'])
    expect([59, 3599, 3600, 31140].map(clock)).toEqual(['0:59', '59:59', '1:00:00', '8:39:00'])
    expect(duration(44.8)).toBe('44.8 s')
    expect(integer(12345)).toBe('12,345')
    const now = new Date(2026, 11, 17, 18, 0)
    expect(chatDate(new Date(2026, 11, 16, 9).toISOString(), now)).toBe('Yesterday')
    expect(chatDate(new Date(2026, 11, 12, 9).toISOString(), now)).toBe('Dec 12')
  })

  it('German', () => {
    setLang('de', { persist: false })
    expect(progressLine(p)).toBe('Schritt 4 von 8')
    expect(remainingLine(p)).toBe('noch ~1:02')
    expect(duration(44.8)).toBe('44,8 s')
    expect(integer(12345)).toBe('12.345')
    const now = new Date(2026, 11, 17, 18, 0)
    expect(chatDate(new Date(2026, 11, 17, 14, 12).toISOString(), now)).toBe('Heute, 14:12')
  })

  it('chat groups: stable ids, labels that match CHAT_GROUPS in both languages', () => {
    const now = new Date(2026, 11, 17, 18, 0)
    const yesterday = new Date(2026, 11, 16, 9).toISOString()
    expect(chatGroupId(yesterday, now)).toBe('yesterday')
    expect([...CHAT_GROUPS]).toEqual(['Today', 'Yesterday', 'This week', 'Older'])
    expect(chatGroup(yesterday, now)).toBe(CHAT_GROUPS[1])
    setLang('de', { persist: false })
    expect(CHAT_GROUPS.map((x) => x)).toEqual(['Heute', 'Gestern', 'Diese Woche', 'Älter'])
    expect(chatGroup(yesterday, now)).toBe(CHAT_GROUPS[1])
  })
})
