import { expect, it } from 'vitest'
import { moveBox, resizeBox, shapeBox, toBox, toTrim, type Edge } from './crop'

const size = { width: 400, height: 300 }
const box = { x: 100, y: 50, width: 200, height: 100 }

it('says the same as the four numbers for the edges', () => {
  expect(toTrim(box, size)).toEqual([100, 50, 100, 150])
  expect(toBox([100, 50, 100, 150], size)).toEqual(box)
})

it('stays inside the picture when it is moved', () => {
  expect(moveBox(box, 10.4, -7.6, size)).toEqual({ ...box, x: 110, y: 42 })
  expect(moveBox(box, 999, 999, size)).toEqual({ ...box, x: 200, y: 200 })
  expect(moveBox(box, -999, -999, size)).toEqual({ ...box, x: 0, y: 0 })
})

it('pulls one edge or corner and leaves the opposite one', () => {
  expect(resizeBox(box, 'w', -20, 99, size)).toEqual({ x: 80, y: 50, width: 220, height: 100 })
  expect(resizeBox(box, 'se', 20, 30, size)).toEqual({ x: 100, y: 50, width: 220, height: 130 })
  expect(resizeBox(box, 'nw', -999, -999, size)).toEqual({ x: 0, y: 0, width: 300, height: 150 })
  // pulled past the opposite edge: it stays a frame and does not turn over
  expect(resizeBox(box, 'e', -999, 0, size)).toEqual({ ...box, width: 8 })
})

it('keeps a chosen shape, whatever is pulled, and never leaves the picture', () => {
  for (const ratio of [1, 4 / 3, 3 / 4, 16 / 9, 2 / 3]) {
    const start = shapeBox({ x: 0, y: 0, ...size }, ratio, size)
    expect(start.width === size.width || start.height === size.height).toBe(true)
    for (const edge of ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'] as Edge[]) {
      for (const [dx, dy] of [[-40, -40], [40, 40], [-999, 999], [999, -999], [3, -70]]) {
        const one = resizeBox(start, edge, dx, dy, size, ratio)
        expect(Math.abs(one.width - one.height * ratio)).toBeLessThanOrEqual(Math.max(1, ratio))
        expect([one.x >= 0, one.y >= 0, one.x + one.width <= size.width, one.y + one.height <= size.height, one.width > 0, one.height > 0]).not.toContain(false)
      }
    }
  }
  expect(shapeBox(box, 1, size)).toEqual({ x: 50, y: 0, width: 300, height: 300 })
})
