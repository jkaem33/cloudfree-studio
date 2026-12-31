import { afterEach, describe, expect, it } from 'vitest'
import type { StudioImage } from '../api/types'
import { setLang } from '../i18n'
import { SIZES, artAction, artLabel, basePrompt, expectedKind, foldSearch, matchesView, modelOf, nearestSize, shownPart, shownPrompt, sizeName, strengthText } from './format'

const img = (patch: Partial<StudioImage> = {}): StudioImage => ({
  id: '20261216-120000-B-0001',
  prompt: 'Eine Brücke im Nebel',
  preset: 'entwurf',
  width: 1216,
  height: 896,
  seed: 1,
  created_at: '2026-12-16T12:00:00Z',
  sheet: 'B-0001',
  ...patch,
})

describe('gallery views on the client (mirror of the server filters)', () => {
  it('matches favourites and the trash, whatever quality an old image has', () => {
    expect(matchesView(img(), 'alle')).toBe(true)
    expect(matchesView(img({ preset: 'final' }), 'alle')).toBe(true)
    expect(matchesView(img({ favorit: true }), 'favoriten')).toBe(true)
    expect(matchesView(img(), 'favoriten')).toBe(false)
    expect(matchesView(img(), 'papierkorb')).toBe(false)
  })
  it('keeps only pictures with enough stars', () => {
    expect([undefined, 3, 4, 5].map((sterne) => matchesView(img({ sterne }), 'alle', '', null, 4))).toEqual([false, false, true, true])
  })
  it('keeps only the active project\'s images (null = all projects)', () => {
    expect(matchesView(img({ projekt_id: 'p-0123456789' }), 'alle', '', 'p-0123456789')).toBe(true)
    expect(matchesView(img(), 'alle', '', 'p-0123456789')).toBe(false)
    expect(matchesView(img({ projekt_id: 'p-aaaaaaaaaa' }), 'alle', '', 'p-0123456789')).toBe(false)
    expect(matchesView(img({ projekt_id: 'p-aaaaaaaaaa' }), 'alle', '', null)).toBe(true)
  })
  it('searches with and without umlauts, all words, instruction and figures too', () => {
    expect(matchesView(img(), 'alle', 'brücke')).toBe(true)
    expect(matchesView(img(), 'alle', 'bruecke')).toBe(true)
    expect(matchesView(img(), 'alle', 'brucke nebel')).toBe(true)
    expect(matchesView(img(), 'alle', 'brücke sonne')).toBe(false)
    expect(matchesView(img({ anweisung: 'Schild sagt Café Luna' }), 'alle', 'cafe')).toBe(true)
    expect(matchesView(img({ figuren: ['Mia'] }), 'alle', 'mia')).toBe(true)
    expect(matchesView(img(), 'alle', 'b-0001')).toBe(true)
    expect(foldSearch('Straße')).toBe('strasse')
  })
})

describe('image kinds', () => {
  afterEach(() => setLang('en', { persist: false }))
  it('labels and running lines (English default)', () => {
    expect(artLabel('verfeinern')).toBeNull()
    expect(artLabel('hochskalieren', 4)).toBe('4×')
    expect(artLabel('text')).toBeNull()
    expect(artAction({ art: 'hochskalieren', upscale: 2, source_sheet: 'B-0012' })).toBe('Enlarging B-0012 2×')
    expect(artAction({ art: 'retusche', source_sheet: null })).toBe('Retouching')
  })
  it('labels and running lines in German', () => {
    setLang('de', { persist: false })
    expect(artLabel('verfeinern')).toBeNull()
    expect(artAction({ art: 'hochskalieren', upscale: 2, source_sheet: 'B-0012' })).toBe('Vergrößert B-0012 2×')
    expect(artAction({ art: 'retusche', source_sheet: null })).toBe('Retuschiert')
  })
  it('names the model of an image, also of one from before there was only one', () => {
    expect(modelOf(img())).toBe('Qwen Image 2.1 Turbo')
    expect(modelOf(img({ preset: 'final' }))).toBe('Qwen Image 2.1')
    expect(modelOf(img({ preset: 'final', model_name: 'Z-Image' }))).toBe('Z-Image')
  })
  it('strength keeps two decimals and sizes have names', () => {
    expect(strengthText(0.55)).toBe('0.55')
    expect(strengthText(1)).toBe('1.0')
    expect(sizeName(1216, 896)).toBe('Landscape')
    expect(sizeName(1664, 704)).toBe('21:9')
    expect(sizeName(2432, 1792)).toBe('2432 × 1792')
    for (const s of SIZES) expect(s.w % 64 + (s.h % 64)).toBe(0)
    setLang('de', { persist: false })
    expect(strengthText(0.55)).toBe('0,55')
    expect(strengthText(1)).toBe('1,0')
    expect(sizeName(1216, 896)).toBe('Quer')
  })
  it('estimates for runs with an input picture scale with the size', () => {
    expect(Math.round(expectedKind('entwurf-bild', 1216, 896, { estimates: { 'entwurf-bild': 40 } } as never))).toBe(40)
    expect(Math.round(expectedKind('hochskalieren-x2', 1216, 896, { estimates: { 'hochskalieren-x2': 18 } } as never))).toBe(18)
  })
})

describe('prompts of edits and figures', () => {
  it('reuses the scene of an edit, never the wrapped instruction', () => {
    const edit = img({
      art: 'bearbeiten',
      prompt: 'Make it night. Keep everything else in the picture exactly the same.',
      prompt_scene: 'a watchmaker in his workshop',
      anweisung: 'Make it night',
    })
    expect(basePrompt(edit)).toBe('a watchmaker in his workshop')
    expect(shownPrompt({ ...edit, art: 'bearbeiten' })).toBe('Make it night')
  })
  it('keeps "@Name" so the figure photo goes along again', () => {
    const fig = img({ prompt: 'Mia (a woman with red hair) reads', prompt_raw: '@Mia reads' })
    expect(basePrompt(fig)).toBe('@Mia reads')
    expect(shownPrompt({ prompt: fig.prompt, prompt_raw: fig.prompt_raw })).toBe('@Mia reads')
    expect(basePrompt(img())).toBe('Eine Brücke im Nebel')
  })
})

it('finds the offered size with the shape of a photo and the part of it that shows', () => {
  expect([[900, 1600], [3024, 4032], [4032, 3024], [1000, 1000], [5000, 1000], [2, 3]].map(([w, h]) => nearestSize(w, h).key))
    .toEqual(['story', 'hoch', 'quer', 'quadrat', 'kino', 'zwei-drei'])
  expect(shownPart({ width: 900, height: 1600 }, 1000, 1000)).toEqual({ width: 1, height: 0.5625 })
  expect(shownPart({ width: 2000, height: 1000 }, 1000, 1000)).toEqual({ width: 0.5, height: 1 })
})
