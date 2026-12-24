import { describe, expect, it } from 'vitest'
import { gridRows, orphanBreak } from './gridRows'

describe('orphanBreak', () => {
  // 1216×896 tiles at 200 px per unit of aspect ratio: ~271 px each, gap 12
  const quer = 1.357 * 200

  it('moves one tile down when the last row would hold a single image', () => {
    // width for three per row: 3·271 + 2·12 = 838 → 7 tiles = 3 + 3 + 1
    const bases = Array(7).fill(quer)
    expect(orphanBreak(bases, 12, 900)).toBe(5)
  })

  it('leaves full and two-tile last rows alone', () => {
    expect(orphanBreak(Array(6).fill(quer), 12, 900)).toBeNull()
    expect(orphanBreak(Array(8).fill(quer), 12, 900)).toBeNull()
  })

  it('does nothing for one line, few tiles or a line of two above', () => {
    expect(orphanBreak(Array(3).fill(quer), 12, 900)).toBeNull()
    // two per row: 2 + 2 + 1, moving one would leave a single tile above
    expect(orphanBreak(Array(5).fill(quer), 12, 560)).toBeNull()
    expect(orphanBreak([], 12, 900)).toBeNull()
    expect(orphanBreak(Array(7).fill(quer), 12, 0)).toBeNull()
  })

  it('follows mixed aspect ratios like the browser', () => {
    // hoch (0,737) tiles are narrower: 147 px; a quer tile alone at the end
    const hoch = 0.737 * 200
    const bases = [hoch, hoch, hoch, hoch, hoch, quer]
    // width 800: 147·5 + 4·12 = 783 fits, the quer tile wraps alone
    expect(orphanBreak(bases, 12, 800)).toBe(4)
  })

  it('keeps the orphan when the two would not fit one row', () => {
    const wide = 600 // a very wide tile: 271 + 12 + 600 is more than the 840 px row
    expect(orphanBreak([quer, quer, quer, wide], 12, 840)).toBeNull()
  })
})

describe('gridRows', () => {
  it('fills the width in full rows and keeps the last one near its basis', () => {
    // 3 square tiles of 200 px and two gaps of 10 fit 640: 20 px are left for all three
    const { rows, breakAt } = gridRows([1, 1, 1, 1, 1], 200, 10, 640)
    expect(breakAt).toBeNull()
    expect(rows.map((r) => [r.start, r.end])).toEqual([[0, 3], [3, 5]])
    expect(rows[0].height).toBeCloseTo(620 / 3 + 10)
    expect(rows[1].top).toBeCloseTo(rows[0].height)
    // 220 px and one more gap are left, the empty ::after takes 10000 of 10200 shares
    expect(rows[1].height).toBeCloseTo(200 + (220 * 100) / 10200 + 10)
  })

  it('starts a new row at the break and knows a tile wider than the grid', () => {
    const { rows, breakAt } = gridRows(Array(7).fill(1), 200, 10, 640)
    expect(breakAt).toBe(5)
    expect(rows.map((r) => r.end - r.start)).toEqual([3, 2, 2])
    expect(gridRows([4], 200, 10, 400).rows[0].height).toBeCloseTo(110)
    expect(gridRows([], 200, 10, 400).rows).toEqual([])
  })

  it('breaks a line that is a third of a pixel too wide, like the browser', () => {
    // 333.33 + 200 + 3 × 120 and four gaps of 12 are 941.33 px
    const line = [5 / 3, 1, 0.6, 0.6, 0.6]
    expect(gridRows([...line, 1, 1], 200, 12, 941).rows[0].end).toBe(4)
    expect(gridRows([...line, 1, 1], 200, 12, 941.32).rows[0].end).toBe(5)
  })
})
