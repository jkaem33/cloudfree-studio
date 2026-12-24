import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { BRAND_CUTS, BrandMark } from './ui'

/** The mark exists as code and as files (web icon, README, desktop start page). They must stay one drawing. */
const FILES: Record<string, string> = {
  ...import.meta.glob<string>('../../public/favicon.svg', { query: '?raw', import: 'default', eager: true }),
  ...import.meta.glob<string>('../../../docs/assets/logo-*.svg', { query: '?raw', import: 'default', eager: true }),
  ...import.meta.glob<string>('../../../desktop/ui/mark.svg', { query: '?raw', import: 'default', eager: true }),
  ...import.meta.glob<string>('../styles/tokens.css', { query: '?raw', import: 'default', eager: true }),
}
const paths = (markup: string) => [...markup.matchAll(/ d="([^"]+)"/g)].map((match) => match[1])

function luminance(hex: string) {
  const [r, g, b] = [1, 3, 5].map((at) => {
    const value = parseInt(hex.slice(at, at + 2), 16) / 255
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
const contrast = (a: string, b: string) => {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (light + 0.05) / (dark + 0.05)
}

describe('brand mark', () => {
  it('uses the small cut below 48 px and the main cut from there on', () => {
    expect(paths(renderToStaticMarkup(<BrandMark size={24} />))).toEqual([...BRAND_CUTS.small])
    expect(paths(renderToStaticMarkup(<BrandMark size={48} />))).toEqual([...BRAND_CUTS.main])
  })

  it('is the same drawing in every file of the repository', () => {
    const drawings = Object.entries(FILES).filter(([path]) => path.endsWith('.svg'))
    expect(drawings.map(([path]) => path.split('/').pop()).sort()).toEqual(['favicon.svg', 'logo-dark.svg', 'logo-light.svg', 'mark.svg'])
    for (const [path, svg] of drawings)
      expect(paths(svg).slice(0, 2), path).toEqual([...BRAND_CUTS[path.endsWith('favicon.svg') ? 'small' : 'main']])
  })

  const themes = () => {
    const [light, dark] = FILES['../styles/tokens.css'].split(':root[data-theme="dark"]')
    const read = (css: string, name: string) => css.match(new RegExp(`\\n  --${name}:\\s*(#[0-9a-f]{6});`))?.[1]
    return [
      { theme: 'light', token: (name: string) => read(light, name)! },
      { theme: 'dark', token: (name: string) => read(dark, name) ?? read(light, name)! },
    ]
  }

  it('stays visible on the window and the sidebar in both themes', () => {
    for (const { theme, token } of themes())
      for (const ground of ['bg', 'bg-side'])
        for (const colour of ['brand', 'brand-bloom'])
          expect(contrast(token(colour), token(ground)), `${theme}: ${colour} on ${ground}`).toBeGreaterThanOrEqual(3)
  })

  it('keeps accents and status colours readable in both themes', () => {
    const grounds = ['bg', 'bg-side', 'bg-muted', 'bg-raised', 'bg-hover', 'bg-selected']
    for (const { theme, token } of themes()) {
      const check = (a: string, b: string, least: number) =>
        expect(contrast(token(a), token(b)), `${theme}: ${a} on ${b}`).toBeGreaterThanOrEqual(least)
      for (const ground of grounds) {
        for (const fill of ['accent', 'accent-2', 'ok', 'wait', 'err']) check(fill, ground, 3)
        for (const ink of ['accent-ink', 'accent-2-ink', 'ok-ink', 'wait-ink', 'err-ink']) check(ink, ground, 4.5)
      }
      for (const [ink, soft] of [['accent-ink', 'accent-soft'], ['accent-ink', 'accent-soft-2'], ['accent-2-ink', 'accent-2-soft'], ['ok-ink', 'ok-soft'], ['wait-ink', 'wait-soft'], ['err-ink', 'err-soft'], ['mark-ink', 'mark-bg']]) check(ink, soft, 4.5)
      check('on-accent', 'accent-strong', 4.5)
      check('on-accent-2', 'accent-2-ink', 4.5)
      check('on-primary', 'err', 4.5)
      check('err-on-ink', 'ink', 4.5)
      check('ink', 'bg-thumb', 4.5)
      for (const ground of ['bg', 'bg-side', 'bg-raised', 'bg-inset']) check('line-control', ground, 3)
    }
  })

  it('lifts the chosen part of a segmented control off its track in both themes', () => {
    for (const { theme, token } of themes()) {
      expect(luminance(token('bg-thumb')), theme).toBeGreaterThan(luminance(token('bg-muted')))
      expect(luminance(token('knob')), theme).toBeGreaterThan(luminance(token('line-control')))
    }
  })

  it('gives every shade that sits on a turned surface its own dark value', () => {
    const [light, dark] = FILES['../styles/tokens.css'].split(':root[data-theme="dark"]')
    const names = (css: string) => new Set([...css.matchAll(/^ {2}--([\w-]+):/gm)].map((m) => m[1]))
    const own = names(dark)
    // the primary button, the toast, the shadows and the page behind a dialog are the reverse in the dark theme
    const turned = [...names(light)].filter((name) => /^(on-primary|on-ink|err-on-ink|shadow|edge-hint|image-edge|scrim|knob|bg-|line|ink|select-chevron)/.test(name))
    expect(turned.length).toBeGreaterThan(25)
    expect(turned.filter((name) => !own.has(name))).toEqual([])
  })

  it('raises the contrast of the dark theme too, after its palette', () => {
    const css = FILES['../styles/tokens.css']
    const more = css.lastIndexOf('@media (prefers-contrast: more)')
    expect(more).toBeGreaterThan(css.indexOf(':root[data-theme="dark"]'))
    expect(css.slice(more)).toContain(':root[data-theme="dark"]')
  })
})
