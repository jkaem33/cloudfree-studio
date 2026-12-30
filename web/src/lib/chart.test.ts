import { describe, expect, it } from 'vitest'
import { chartNumber, parseChart, slices, tableOnly, ticks } from './chart'

const chart = (more: object = {}) => JSON.stringify({ type: 'bar', title: 'Rent', unit: '€', labels: ['Jan', 'Feb'], series: [{ name: 'Rent', values: [800, 820] }], ...more })

describe('chart blocks', () => {
  it('reads the JSON the model is asked for', () => {
    expect(parseChart(chart())).toEqual({ type: 'bar', title: 'Rent', unit: '€', labels: ['Jan', 'Feb'], series: [{ name: 'Rent', values: [800, 820] }] })
  })

  it('reads numbers written as text and leaves a gap where one is missing', () => {
    expect(['1.200', '1,200', '12,5', '12.5 %', '€ 800', '−3', '1.234.567,8', '1,234.5', '0,125', '10 000'].map(chartNumber)).toEqual([1200, 1200, 12.5, 12.5, 800, -3, 1234567.8, 1234.5, 0.125, 10000])
    expect(['', 'n/a', '3 to 5 km', null, true, NaN].map(chartNumber)).toEqual([null, null, null, null, null, null])
    expect(parseChart(chart({ labels: ['a', 'b', 'c'] }))!.series[0].values).toEqual([800, 820, null])
  })

  it('finds steps for values that are almost equal, very large or very small', () => {
    for (const [low, high] of [[1e16, 1e16 + 2], [72.1, 72.10000000000001], [-1e100, 1e100], [0, 5e-324], [0, 0], [-3, -3]]) {
      const steps = ticks(low, high)
      expect(steps.length, `${low} to ${high}`).toBeLessThan(15)
      expect(steps.every(Number.isFinite)).toBe(true)
    }
    expect(chartNumber(1e308)).toBeNull()
    expect(chartNumber('x' + ' '.repeat(100_000) + 'x')).toBeNull()
  })

  it('leaves anything else as code', () => {
    for (const bad of ['', '{', '[]', 'null', chart({ type: 'radar' }), chart({ labels: [] }), chart({ series: [] }), chart({ series: [{ values: ['x', 'y'] }] }), chart({ series: [null] })]) expect(parseChart(bad), bad).toBeNull()
  })

  it('leaves a chart with too many numbers as code', () => {
    const wide = (labels: number, series: number) =>
      parseChart(chart({ labels: Array(labels).fill('a'), series: Array(series).fill({ name: 'x', values: Array(labels).fill(1) }) }))
    expect(wide(200, 25)!.labels).toHaveLength(200)
    expect(wide(201, 1)).toBeNull()
    expect(wide(200, 26)).toBeNull()
  })

  it('shows a table where a picture would mislead', () => {
    const read = (more: object) => tableOnly(parseChart(chart(more))!)
    const one = { name: 'x', values: [1, 2] }
    expect(read({})).toBe(false)
    expect(read({ series: Array(7).fill(one) })).toBe(true)
    expect(read({ type: 'pie' })).toBe(false)
    expect(read({ type: 'pie', series: [one, one] })).toBe(true)
    expect(read({ type: 'pie', series: [{ values: [3, -1] }] })).toBe(true)
  })

  it('puts round steps on the axis that hold every value', () => {
    expect(ticks(0, 820)).toEqual([0, 200, 400, 600, 800, 1000])
    expect(ticks(-3, 4)).toEqual([-4, -2, 0, 2, 4])
    expect(ticks(0, 0.3)).toEqual([0, 0.1, 0.2, 0.3])
    expect(ticks(0, 0)[0]).toBe(0)
    for (const [a, b] of [[0, 7], [98, 103], [-0.02, 0.013], [0, 1e9], [5, 5], [-5, -5]]) {
      const t = ticks(a, b)
      expect(t[0]).toBeLessThanOrEqual(a)
      expect(t.at(-1)).toBeGreaterThanOrEqual(b)
      expect(t.length).toBeLessThan(9)
    }
  })

  it('adds up small slices, so that no color is used twice', () => {
    const labels = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']
    const got = slices(parseChart(chart({ type: 'pie', labels, series: [{ values: [1, 2, 3, 4, 5, 6, 7, 0] }] }))!)
    expect(got.map((s) => s.value)).toEqual([7, 6, 5, 4, 3, 3])
    expect(got.at(-1)!.rest).toBe(2)
  })
})
