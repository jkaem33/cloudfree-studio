/**
 * Charts in answers: a ```chart block with JSON (the server tells the model about it,
 * chat_context.py "context.charts"; the exports read it too, charts.py).
 *
 * Models write JSON with small mistakes. What can be read without guessing is read: numbers as
 * text ("1.200", "12,5 %"), a missing comma does not. Without a valid chart the block stays code.
 */
import type { Lang } from '../i18n'

export type ChartType = 'bar' | 'line' | 'area' | 'pie'
export interface ChartSeries {
  name: string
  values: (number | null)[]
}
export interface ChartSpec {
  type: ChartType
  title: string
  unit: string
  labels: string[]
  series: ChartSeries[]
}

/** As many colors can be told apart next to each other. More series are shown as a table. */
export const SERIES_MAX = 6
/** More labels, or numbers in all, are no chart anybody reads (the exports have the same limits, charts.py). */
const LABELS_MAX = 200, CELLS_MAX = 5_000

const line = (value: unknown, max = 200) => (typeof value === 'string' || typeof value === 'number' ? String(value).replace(/\s+/g, ' ').trim().slice(0, max) : '')

/** Longer text is no number; larger numbers cannot be drawn. */
const NUMBER_CHARS = 60, LARGEST = 1e100

/** 12, "12", "12.5", "12,5", "1.200", "1,200", "12 %", "€ 800"; null for anything else. */
export function chartNumber(value: unknown): number | null {
  if (typeof value === 'number') return Math.abs(value) <= LARGEST ? value : null
  if (typeof value !== 'string' || value.length > NUMBER_CHARS) return null
  const found = /^[^\d+\-−.,]*([+\-−]?[\d.,'’\s]*\d)[^\d]*$/.exec(value.trim())
  if (!found) return null
  let text = found[1].replace(/[\s'’]/g, '').replace('−', '-')
  const comma = text.lastIndexOf(','), dot = text.lastIndexOf('.')
  if (comma >= 0 && dot >= 0) text = comma > dot ? text.replace(/\./g, '').replace(',', '.') : text.replace(/,/g, '')
  // one kind of sign: groups of three are thousands, anything else is the decimal sign
  else if (/^[+-]?[1-9]\d{0,2}([.,]\d{3})+$/.test(text)) text = text.replace(/[.,]/g, '')
  else text = text.replace(',', '.')
  const number = Number(text)
  return Number.isFinite(number) ? number : null
}

export function parseChart(code: string): ChartSpec | null {
  let data: Record<string, unknown>
  try {
    data = JSON.parse(code) as Record<string, unknown>
  } catch {
    return null
  }
  if (!data || typeof data !== 'object') return null
  const type = { bar: 'bar', column: 'bar', line: 'line', area: 'area', pie: 'pie', donut: 'pie', doughnut: 'pie' }[line(data.type).toLowerCase()] as ChartType | undefined
  if (!type || !Array.isArray(data.labels) || !Array.isArray(data.series)) return null
  if (data.labels.length > LABELS_MAX || data.labels.length * data.series.length > CELLS_MAX) return null
  const labels = data.labels.map((v) => line(v, 80))
  if (!labels.length) return null
  const series = data.series.map((s: unknown) => {
    const { name, values } = (s ?? {}) as { name?: unknown; values?: unknown }
    return { name: line(name, 80), values: Array.isArray(values) ? labels.map((_, i) => chartNumber(values[i])) : [] }
  })
  if (!series.length || series.some((s) => !s.values.some((v) => v !== null))) return null
  return { type, title: line(data.title), unit: line(data.unit, 20), labels, series }
}

/** Why this chart is shown as a table only; null when it can be drawn. */
export function tableOnly(chart: ChartSpec): boolean {
  if (chart.type !== 'pie') return chart.series.length > SERIES_MAX
  const values = chart.series[0].values
  // parts of a whole: one series, nothing below zero, something above it
  return chart.series.length > 1 || values.some((v) => v !== null && v < 0) || !values.some((v) => v)
}

/** Round steps for an axis from `low` to `high`, zero included for bars and areas. */
export function ticks(low: number, high: number, count = 5): number[] {
  // Equal, or as good as: the steps between would be smaller than the numbers can hold.
  if (high - low <= Math.max(Math.abs(low), Math.abs(high), 1e-100) * 1e-9) high = Math.abs(low) < 1e-100 ? 1 : low + Math.abs(low)
  const raw = (high - low) / count
  const power = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].find((m) => m * power >= raw * 0.999)! * power
  const out: number[] = []
  for (let i = Math.floor(low / step + 1e-9); ; i++) {
    out.push(Number((i * step).toPrecision(12)))
    if (i * step >= high - step * 1e-9) return out
  }
}

/** Slices, the largest first; what does not get a color of its own is added up in one (`rest`: how many). */
export function slices(chart: ChartSpec): { label: string; value: number; rest: number }[] {
  const all = chart.labels
    .map((label, i) => ({ label, value: chart.series[0].values[i] ?? 0, rest: 0 }))
    .filter((s) => s.value > 0)
    .sort((a, b) => b.value - a.value)
  if (all.length <= SERIES_MAX) return all
  const small = all.slice(SERIES_MAX - 1)
  return [...all.slice(0, SERIES_MAX - 1), { label: '', value: small.reduce((sum, s) => sum + s.value, 0), rest: small.length }]
}

const formats = new Map<string, Intl.NumberFormat>()
export function formatted(value: number, lang: Lang, compact = false): string {
  const key = `${lang}${compact}`
  if (!formats.has(key)) formats.set(key, new Intl.NumberFormat(lang, compact ? { notation: 'compact', maximumFractionDigits: 1 } : { maximumFractionDigits: 2 }))
  return formats.get(key)!.format(value).replace(/^-/, '−')
}
export const withUnit = (value: number | null, unit: string, lang: Lang) =>
  value === null ? '–' : `${formatted(value, lang)}${unit ? (unit === '%' && lang === 'en' ? unit : `\u00a0${unit}`) : ''}`
