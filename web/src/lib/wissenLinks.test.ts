import { describe, expect, it } from 'vitest'
import { passagePlace, sourceFromHref, splitSources } from './wissenLinks'

describe('source markers', () => {
  it('turns [W1] and [W1, W3] into links within range', () => {
    const out = splitSources('Die Miete steht im Vertrag [W1] und im Brief [W2, W3].', 3)
    const links = out.filter((n) => n.type === 'link').map((n) => n.url)
    expect(links).toEqual(['#wissen-1', '#wissen-2', '#wissen-3'])
    expect(out[0]).toEqual({ type: 'text', value: 'Die Miete steht im Vertrag ' })
  })
  it('leaves unknown numbers and other brackets as text', () => {
    expect(splitSources('Quelle [W4] und [Anhang]', 3)).toEqual([{ type: 'text', value: 'Quelle [W4] und [Anhang]' }])
  })
  it('reads the number back and names the place', () => {
    expect(sourceFromHref('#wissen-2')).toBe(2)
    expect(sourceFromHref('#seite-2')).toBeNull()
    expect(passagePlace({ seite: 3 })).toBe('S. 3')
    expect(passagePlace({ zeile: 12 })).toBe('ab Zeile 12')
    expect(passagePlace({})).toBe('')
  })
})
