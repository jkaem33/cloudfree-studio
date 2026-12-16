import { describe, expect, it } from 'vitest'
import {
  HISTORY_MAX,
  STYLES,
  englishFieldProps,
  hasStyle,
  historyStep,
  mergeHistory,
  promptLang,
  pushHistory,
  toggleStyle,
  wantsHistoryDown,
  wantsHistoryUp,
} from './promptTools'

const film = STYLES.find((s) => s.key === 'film')!
const bw = STYLES.find((s) => s.key === 'schwarzweiss')!

describe('style building blocks', () => {
  it('appends with a comma and takes the fragment out again', () => {
    const p = 'A lighthouse in morning fog'
    const on = toggleStyle(p, film)
    expect(on).toBe(`A lighthouse in morning fog, ${film.fragment}`)
    expect(hasStyle(on, film)).toBe(true)
    expect(toggleStyle(on, film)).toBe(p)
  })

  it('works on an empty prompt and with trailing commas', () => {
    expect(toggleStyle('', film)).toBe(film.fragment)
    expect(toggleStyle('A cup of coffee, ', film)).toBe(`A cup of coffee, ${film.fragment}`)
    expect(toggleStyle(film.fragment, film)).toBe('')
  })

  it('removes one style and keeps the others', () => {
    const both = toggleStyle(toggleStyle('A bridge', film), bw)
    expect(toggleStyle(both, film)).toBe(`A bridge, ${bw.fragment}`)
    // fragment first, then text
    expect(toggleStyle(`${film.fragment}, a bridge`, film)).toBe('a bridge')
  })

  it('finds a fragment regardless of case and line breaks', () => {
    expect(hasStyle(`x, ${film.fragment.toUpperCase().replace(/ /, '\n')}`, film)).toBe(true)
  })

  it('every fragment is English and short', () => {
    for (const s of STYLES) {
      expect(s.fragment).toMatch(/^[a-z0-9 ,]+$/i)
      expect(s.fragment.length).toBeLessThan(90)
    }
  })
})

describe('prompt history', () => {
  it('keeps the newest first without repeats and caps the length', () => {
    let h: string[] = []
    h = pushHistory(h, 'a')
    h = pushHistory(h, 'b')
    h = pushHistory(h, '  a ')
    expect(h).toEqual(['a', 'b'])
    expect(pushHistory(h, '   ')).toEqual(['a', 'b'])
    for (let i = 0; i < 80; i++) h = pushHistory(h, `p${i}`)
    expect(h).toHaveLength(HISTORY_MAX)
    expect(h[0]).toBe('p79')
  })

  it('fills up from the gallery without duplicates', () => {
    expect(mergeHistory(['a', 'b'], ['b', 'c', ' c ', ''])).toEqual(['a', 'b', 'c'])
  })

  it('steps up to the oldest and down back to the own text', () => {
    expect(historyStep(3, -1, 'up')).toBe(0)
    expect(historyStep(3, 2, 'up')).toBeNull()
    expect(historyStep(3, 0, 'down')).toBe(-1)
    expect(historyStep(3, -1, 'down')).toBeNull()
    expect(historyStep(0, -1, 'up')).toBeNull()
  })

  it('arrow up only leaves the field at its start', () => {
    expect(wantsHistoryUp('', 0, 0, false)).toBe(true)
    expect(wantsHistoryUp('a cat', 0, 0, false)).toBe(true)
    expect(wantsHistoryUp('a cat', 3, 3, false)).toBe(false)
    expect(wantsHistoryUp('a cat', 5, 5, true)).toBe(true)
    expect(wantsHistoryUp('a\ncat', 4, 4, true)).toBe(false)
    expect(wantsHistoryUp('a cat', 0, 3, false)).toBe(false)
  })

  it('arrow down only while browsing, from the last line', () => {
    expect(wantsHistoryDown('a cat', 5, 5, false)).toBe(false)
    expect(wantsHistoryDown('a cat', 2, 2, true)).toBe(true)
    expect(wantsHistoryDown('a\ncat', 0, 0, true)).toBe(false)
  })
})

describe('prompt language', () => {
  it('tells English prompts from German ideas', () => {
    expect(promptLang('A lighthouse in the morning fog, shot on 35mm film')).toBe('en')
    expect(promptLang('Portrait of an old fisherwoman with soft window light')).toBe('en')
    expect(promptLang('Change the sign so it reads "Café Luna"')).toBe('en')
    expect(promptLang('Ein Leuchtturm im Morgennebel, ruhige See')).toBe('de')
    expect(promptLang('Porträt einer alten Fischerin')).toBe('de')
    expect(promptLang('Mach es Nacht')).toBeNull()
    expect(promptLang('')).toBeNull()
  })

  it('English fields get lang, no autocorrect and no spell check', () => {
    expect(englishFieldProps('A cat on the roof, soft light')).toEqual({
      lang: 'en',
      spellCheck: false,
      autoCorrect: 'off',
      autoCapitalize: 'off',
    })
    expect(englishFieldProps('Eine Katze auf dem Dach')).toEqual({ lang: 'de' })
    expect(englishFieldProps('', 'en').lang).toBe('en')
  })
})
