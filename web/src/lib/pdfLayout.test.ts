import { expect, it } from 'vitest'
import { PAGE_GAP, nextZoom, pageAt, pageScales, pageTops, pagesNear, sharpness } from './pdfLayout'

it('knows which pages stand where', () => {
  const tops = pageTops([{ w: 100, h: 200 }, { w: 100, h: 100 }, { w: 100, h: 200 }], [2, 2, 2])
  expect(tops[1] - tops[0]).toBe(400 + PAGE_GAP)
  expect([0, tops[1] + 5, 99_999].map((y) => pageAt(tops, y))).toEqual([0, 1, 2])
  const [first, last] = pagesNear(pageTops(Array(300).fill({ w: 100, h: 800 }), Array(300).fill(1)), 100_000, 700)
  expect(first).toBeGreaterThan(100)
  expect(last - first).toBeLessThan(8)
})

it('fits the usual page to the panel, and only a wider one gets smaller', () => {
  const [tall, wide] = [{ w: 800, h: 1100 }, { w: 1100, h: 800 }]
  const room = 400 + 2 * PAGE_GAP
  const mixed = pageScales([tall, tall, wide, tall], null, room)
  expect(mixed).toEqual([0.5, 0.5, 400 / 1100, 0.5])
  expect(pageScales([wide, tall, tall], null, room)[1]).toBe(0.5)
  expect(pageScales([tall, wide], 1.5, room)).toEqual([1.5, 1.5])
  expect(pageScales([{ w: 9_000_000, h: 10 }], null, room)).toEqual([0.1])
  expect(pageScales([tall], null, 0)).toEqual([1])
})

it('steps through the zoom and keeps huge pages within what a canvas can hold', () => {
  expect(nextZoom(1, 1)).toBeGreaterThan(1)
  expect(nextZoom(nextZoom(1, 1), -1)).toBe(1)
  expect(nextZoom(99, 1)).toBe(99)
  expect(sharpness(800, 1100, 2)).toBe(2)
  expect(sharpness(9000, 9000, 2) * 9000).toBeLessThanOrEqual(4001)
})
