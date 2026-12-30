import { useSyncExternalStore } from 'react'
import { onTheme, safeColors } from '../lib/theme'

/** With "Colors that are easier to tell apart" the series of a chart also differ in pattern and dash. */
export const useChartMarks = () => useSyncExternalStore(onTheme, safeColors)

const LINES = ['', 'M0,8L8,0', 'M0,0L8,8', 'M4,0V8', 'M0,4H8', 'M0,8L8,0M0,0L8,8']
const DASHES = [undefined, '7 5', '2 5', '12 5', '12 5 2 5', '5 3']
export const dashOf = (series: number) => DASHES[series % DASHES.length]
export const patternOf = (id: string, series: number) => (series % LINES.length ? `url(#${id}-${series % LINES.length})` : undefined)

/** Lines in the ground colour, laid over the fill of series 2 to 6. The first series stays plain. */
export function ChartPatterns({ id }: { id: string }) {
  return (
    <defs>
      {LINES.map((d, i) => d && (
        <pattern key={i} id={`${id}-${i}`} width={8} height={8} patternUnits="userSpaceOnUse">
          <path d={d} stroke="var(--bg)" strokeWidth={1.6} fill="none" strokeLinecap="square" />
        </pattern>
      ))}
    </defs>
  )
}

/** The key of a series in the legend: its colour, and with marks its pattern or dash too. */
export function ChartKey({ series, line, id }: { series: number; line?: boolean; id?: string }) {
  const color = `var(--chart-${series + 1})`
  if (!id) return <span className={line ? 'chart__key chart__key--line' : 'chart__key'} style={{ background: color }} aria-hidden />
  return (
    <svg className="chart__mark" width={line ? 28 : 16} height={12} aria-hidden>
      {line ? <path d="M1,6H27" stroke={color} strokeWidth={3} strokeDasharray={dashOf(series)} fill="none" /> : <>
        <rect width={16} height={12} rx={3} fill={color} />
        {patternOf(id, series) && <rect width={16} height={12} rx={3} fill={patternOf(id, series)} />}
      </>}
    </svg>
  )
}
