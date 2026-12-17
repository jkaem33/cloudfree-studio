import { describe, expect, it } from 'vitest'
import { bilder, inChunks, matchScore, nextSelection, promptSnippet, rangeIds, rank, sheetQuery } from './palette'
import { setLang } from '../i18n'

describe('sheet numbers in the palette', () => {
  it('reads what people type', () => {
    for (const q of ['B-0012', 'b-0012', 'B12', 'b 12', '0012', '12', ' B-12 ']) expect(sheetQuery(q)).toBe('B-0012')
    expect(sheetQuery('B-12345')).toBe('B-12345')
  })
  it('ignores words', () => {
    for (const q of ['', 'B-', 'Bild 12', 'b12a', '12 13', 'Brücke']) expect(sheetQuery(q)).toBeNull()
  })
})

describe('matching', () => {
  it('needs every word, folded', () => {
    expect(matchScore('Qwen entladen', 'qwen')).toBeGreaterThan(0)
    expect(matchScore('Qwen entladen', 'entl qw')).toBeGreaterThan(0)
    expect(matchScore('Brücke im Nebel', 'bruecke')).toBeGreaterThan(0)
    expect(matchScore('Qwen entladen', 'final')).toBe(0)
  })
  it('ranks starts of text and words first', () => {
    const items = ['Papierkorb anzeigen', 'Neuer Chat', 'Zu Chat wechseln', 'Chats durchsuchen']
    expect(rank(items, 'chat', (x) => x)).toEqual(['Chats durchsuchen', 'Neuer Chat', 'Zu Chat wechseln'])
    expect(rank(items, '', (x) => x)).toEqual(items)
  })
})

describe('multi-select', () => {
  const order = ['a', 'b', 'c', 'd', 'e']
  it('range in either direction', () => {
    expect(rangeIds(order, 'b', 'd')).toEqual(['b', 'c', 'd'])
    expect(rangeIds(order, 'd', 'b')).toEqual(['b', 'c', 'd'])
    expect(rangeIds(order, 'x', 'c')).toEqual(['c'])
  })
  it('a plain click opens unless something is selected', () => {
    expect(nextSelection(new Set(), order, null, 'a', { toggle: false, range: false })).toBeNull()
    expect([...nextSelection(new Set(['a']), order, 'a', 'c', { toggle: false, range: false })!]).toEqual(['a', 'c'])
    expect([...nextSelection(new Set(['a', 'c']), order, 'c', 'c', { toggle: false, range: false })!]).toEqual(['a'])
  })
  it('⌘ toggles, ⇧ adds the range from the anchor', () => {
    expect([...nextSelection(new Set(), order, null, 'b', { toggle: true, range: false })!]).toEqual(['b'])
    expect([...nextSelection(new Set(['b']), order, 'b', 'e', { toggle: false, range: true })!].sort()).toEqual(['b', 'c', 'd', 'e'])
    // without an anchor, ⇧ starts a selection with this tile
    expect([...nextSelection(new Set(), order, null, 'c', { toggle: false, range: true })!]).toEqual(['c'])
  })
  it('counts in English', () => {
    expect(bilder(1)).toBe('1 image')
    expect(bilder(3)).toBe('3 images')
    expect(bilder(1200)).toBe('1,200 images')
  })
  it('counts in German', () => {
    setLang('de', { persist: false })
    try {
      expect(bilder(1)).toBe('1 Bild')
      expect(bilder(3)).toBe('3 Bilder')
      expect(bilder(1200)).toBe('1.200 Bilder')
    } finally {
      setLang('en', { persist: false })
    }
  })
})

describe('bulk requests in chunks', () => {
  const ids = Array.from({ length: 450 }, (_, i) => `id${i}`)
  it('splits into requests of at most 200 and merges the answers', async () => {
    const sizes: number[] = []
    const r = await inChunks(ids, async (chunk) => {
      sizes.push(chunk.length)
      return { ok: chunk.filter((id) => id !== 'id7'), fehlt: chunk.includes('id7') ? ['id7'] : [], images: chunk.slice(0, 1) }
    })
    expect(sizes).toEqual([200, 200, 50])
    expect(r.ok).toHaveLength(449)
    expect(r.fehlt).toEqual(['id7'])
    expect(r.images).toEqual(['id0', 'id200', 'id400'])
  })
  it('a chunk with only missing images counts as missing; all missing throws', async () => {
    const notFound = Object.assign(new Error('weg'), { status: 404 })
    const r = await inChunks(ids, async (chunk) => {
      if (chunk[0] === 'id200') throw notFound
      return { ok: chunk, fehlt: [], images: [] }
    })
    expect(r.ok).toHaveLength(250)
    expect(r.fehlt).toHaveLength(200)
    await expect(inChunks(ids, async () => { throw notFound })).rejects.toBe(notFound)
  })
  it('other errors stop at once', async () => {
    const boom = Object.assign(new Error('kaputt'), { status: 500 })
    let calls = 0
    await expect(inChunks(ids, async () => { calls++; throw boom })).rejects.toBe(boom)
    expect(calls).toBe(1)
  })
})

describe('prompt snippet', () => {
  const prompt =
    'Candid photo of an elderly watchmaker at his workbench, warm window light, the sign on the wall reads "Uhrmacherei Brenner", shallow depth of field'
  it('shows the part around the match', () => {
    const s = promptSnippet(prompt, 'brenner', 80)
    expect(s.startsWith('…')).toBe(true)
    expect(s).toContain('Brenner')
    expect(s.length).toBeLessThanOrEqual(80)
  })
  it('folds umlauts like the search', () => {
    const s = promptSnippet(`${'x '.repeat(60)}eine alte Brücke im Nebel`, 'bruecke', 50)
    expect(s).toContain('Brücke')
  })
  it('starts at the beginning when the match is early or missing', () => {
    expect(promptSnippet(prompt, 'watchmaker', 80).startsWith('Candid photo')).toBe(true)
    expect(promptSnippet(prompt, 'zzz', 80).startsWith('Candid photo')).toBe(true)
    expect(promptSnippet('kurz', 'kurz')).toBe('kurz')
  })
})

