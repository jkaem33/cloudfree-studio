import { describe, expect, it } from 'vitest'
import { passagePlace, sourceFromHref, splitSources } from './knowledgeLinks'
import { setLang } from '../i18n'

describe('source markers', () => {
  it('turns [W1] and [W1, W3] into links within range', () => {
    const out = splitSources('Die Miete steht im Vertrag [W1] und im Brief [W2, W3].', 3)
    const links = out.filter((n) => n.type === 'link').map((n) => n.url)
    expect(links).toEqual(['#wissen-1', '#wissen-2', '#wissen-3'])
    expect(out[0]).toEqual({ type: 'text', value: 'Die Miete steht im Vertrag ' })
  })
  it('takes round brackets around a marker with it, but not a lone one', () => {
    const out = splitSources('Frau Brandt ([W1]). Siehe (Notiz [W2]) und [W1])', 2)
    expect(out.map((n) => (n.type === 'link' ? `<${n.url}>` : n.value)).join('')).toBe(
      'Frau Brandt <#wissen-1>. Siehe (Notiz <#wissen-2>) und <#wissen-1>)',
    )
  })
  it('leaves unknown numbers and other brackets as text', () => {
    expect(splitSources('Quelle [W4] und [Anhang]', 3)).toEqual([{ type: 'text', value: 'Quelle [W4] und [Anhang]' }])
  })
  it('reads the number back and names the place', () => {
    expect(sourceFromHref('#wissen-2')).toBe(2)
    expect(sourceFromHref('#seite-2')).toBeNull()
    expect(passagePlace({ seite: 3 })).toBe('p. 3')
    expect(passagePlace({ zeile: 1200 })).toBe('from line 1200')
    expect(passagePlace({})).toBe('')
  })
  it('names the place in German', () => {
    setLang('de', { persist: false })
    try {
      expect(passagePlace({ seite: 3 })).toBe('S. 3')
      expect(passagePlace({ zeile: 12 })).toBe('ab Zeile 12')
    } finally {
      setLang('en', { persist: false })
    }
  })
})
