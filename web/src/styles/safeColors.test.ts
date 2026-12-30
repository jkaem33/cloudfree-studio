import { describe, expect, it } from 'vitest'
import css from './tokens.css?raw'

/* The option "Colors that are easier to tell apart": measured, not looked at. */

const block = (selector: string) => {
  const at = css.indexOf(`${selector} {`)
  expect(at, selector).toBeGreaterThan(0)
  return css.slice(at, css.indexOf('\n}', at))
}
const LIGHT = [block('\n:root[data-colors="safe"]:not([data-theme="dark"])'), block('\n:root')]
const DARK = [block('\n:root[data-theme="dark"][data-colors="safe"]'), block('\n:root[data-theme="dark"]'), block('\n:root')]
const read = (layers: string[], name: string) => {
  for (const layer of layers) {
    const hex = layer.match(new RegExp(`\\n  --${name}:\\s*(#[0-9a-f]{6});`))?.[1]
    if (hex) return hex
  }
  throw new Error(`no colour for ${name}`)
}

type Rgb = [number, number, number]
const linear = (hex: string) => [1, 3, 5].map((at) => {
  const v = parseInt(hex.slice(at, at + 2), 16) / 255
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
}) as Rgb
const contrast = (a: string, b: string) => {
  const [light, dark] = [a, b].map((hex) => linear(hex)).map(([r, g, b]) => 0.2126 * r + 0.7152 * g + 0.0722 * b).sort((x, y) => y - x)
  return (light + 0.05) / (dark + 0.05)
}
/** What is left of a colour for people without one kind of cone (Machado, Oliveira, Fernandes 2009, severity 1). */
const SIGHT = {
  normal: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  protanopia: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deuteranopia: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
  tritanopia: [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.3039]],
} as const
/** OKLab: distances in it follow what people see. */
function lab([r, g, b]: Rgb): Rgb {
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s]
}
function apart(a: string, b: string): { sight: string; distance: number } {
  const seen = (hex: string, matrix: readonly (readonly number[])[]) => {
    const c = linear(hex)
    return lab(matrix.map((row) => Math.min(1, Math.max(0, row[0] * c[0] + row[1] * c[1] + row[2] * c[2]))) as Rgb)
  }
  return Object.entries(SIGHT).map(([sight, matrix]) => {
    const [x, y] = [seen(a, matrix), seen(b, matrix)]
    return { sight, distance: 100 * Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]) }
  }).sort((x, y) => x.distance - y.distance)[0]
}
const pairs = <T,>(list: readonly T[]) => list.flatMap((a, i) => list.slice(i + 1).map((b) => [a, b] as const))

describe.each([['light', LIGHT], ['dark', DARK]] as const)('colours that are easier to tell apart, %s', (_, layers) => {
  const token = (name: string) => read([...layers], name)
  const far = (names: readonly string[], least: number) => {
    for (const [a, b] of pairs(names)) {
      const { sight, distance } = apart(token(a), token(b))
      expect(distance, `${a} and ${b} with ${sight}`).toBeGreaterThanOrEqual(least)
    }
  }

  it('keeps ready, waiting, errors and running work apart, and the grounds of a difference', () => {
    far(['ok', 'wait', 'err', 'accent-2'], 15)
    far(['ok-soft', 'err-soft'], 8)
    far(['ok-ink', 'err-ink'], 10)
  })
  it('keeps every two of the six chart colours apart, not only neighbours', () => {
    far([1, 2, 3, 4, 5, 6].map((n) => `chart-${n}`), 15)
  })
  it('keeps the contrast rules of DESIGN.md', () => {
    const check = (a: string, b: string, least: number) => expect(contrast(token(a), token(b)), `${a} on ${b}`).toBeGreaterThanOrEqual(least)
    for (const ground of ['bg', 'bg-side', 'bg-muted', 'bg-raised', 'bg-hover', 'bg-selected']) {
      for (const fill of ['ok', 'wait', 'err', 'accent-2']) check(fill, ground, 3)
      for (const ink of ['ok-ink', 'wait-ink', 'err-ink', 'accent-2-ink']) check(ink, ground, 4.5)
    }
    for (const n of [1, 2, 3, 4, 5, 6]) for (const ground of ['bg', 'bg-raised', 'code-bg']) check(`chart-${n}`, ground, 3)
    for (const ink of ['ok', 'wait', 'err', 'accent-2']) check(`${ink}-ink`, `${ink}-soft`, 4.5)
    for (const ground of ['ok-soft', 'err-soft', 'wait-soft']) check('ink', ground, 4.5)
    check('on-accent-2', 'accent-2-ink', 4.5)
    check('on-accent-2', 'accent-2', 4.5)
    check('on-primary', 'err', 4.5)
  })
})

it('the normal palette would not do: ready and an error look alike without green cones', () => {
  expect(apart(read([LIGHT[1]], 'ok'), read([LIGHT[1]], 'err')).distance).toBeLessThan(8)
})
