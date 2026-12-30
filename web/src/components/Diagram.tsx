/** Charts, flowcharts and sequence diagrams of an answer, drawn as SVG. What is read and where things go: lib/chart.ts, mermaid.ts, diagram.ts. */
import { useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { tableOnly, parseChart, slices, ticks, type ChartSpec } from '../lib/chart'
import { FONT, LINE_HEIGHT, placeFlow, placeSequence, textWidth, type PlacedEdge, type PlacedFlow, type PlacedNode, type PlacedSequence } from '../lib/diagram'
import { parseMermaid } from '../lib/mermaid'
import { useLang, useT, type Lang } from '../i18n'
import { ChartKey, ChartPatterns, dashOf, patternOf, useChartMarks } from './ChartMarks'
import './diagram.css'

export type Drawing =
  | { kind: 'chart'; chart: ChartSpec }
  | { kind: 'flow'; flow: PlacedFlow }
  | { kind: 'sequence'; sequence: PlacedSequence }

export const DRAWN_LANGS = new Set(['chart', 'mermaid'])

/** What a code block of the languages above shows; null: it stays code. */
export function readDrawing(lang: string, code: string): Drawing | null {
  try {
    const read = lang === 'chart' ? parseChart(code) : parseMermaid(code)
    if (!read) return null
    if (!('kind' in read)) return { kind: 'chart', chart: read }
    return read.kind === 'flow' ? { kind: 'flow', flow: placeFlow(read) } : { kind: 'sequence', sequence: placeSequence(read) }
  } catch {
    return null // the answer matters more than its picture
  }
}

export function DrawingView({ drawing }: { drawing: Drawing }) {
  if (drawing.kind === 'chart') return <ChartView chart={drawing.chart} />
  if (drawing.kind === 'flow') return <FlowView flow={drawing.flow} />
  return <SequenceView sequence={drawing.sequence} />
}

/* ---------- charts ---------- */

const formats = new Map<string, Intl.NumberFormat>()
function formatted(value: number, lang: Lang, compact = false): string {
  const key = `${lang}${compact}`
  if (!formats.has(key)) formats.set(key, new Intl.NumberFormat(lang, compact ? { notation: 'compact', maximumFractionDigits: 1 } : { maximumFractionDigits: 2 }))
  return formats.get(key)!.format(value).replace(/^-/, '−')
}
const withUnit = (value: number | null, unit: string, lang: Lang) =>
  value === null ? '–' : `${formatted(value, lang)}${unit ? (unit === '%' && lang === 'en' ? unit : `\u00a0${unit}`) : ''}`

export function ChartTable({ chart }: { chart: ChartSpec }) {
  const lang = useLang()
  const t = useT()
  return (
    <table className="chart-table">
      {chart.title && <caption>{chart.title}</caption>}
      {chart.series.some((s) => s.name) && (
        <thead>
          <tr>
            <td />
            {chart.series.map((s, i) => <th key={i} scope="col">{s.name || t('chatTools.diagram.value')}</th>)}
          </tr>
        </thead>
      )}
      <tbody>
        {chart.labels.map((label, i) => (
          <tr key={i}>
            <th scope="row">{label}</th>
            {chart.series.map((s, j) => <td key={j}>{withUnit(s.values[i], chart.unit, lang)}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

const color = (i: number) => `var(--chart-${i + 1})`

function ChartView({ chart }: { chart: ChartSpec }) {
  const titleId = useId()
  if (tableOnly(chart)) return <ChartTable chart={chart} />
  return (
    <figure className="chart" aria-labelledby={chart.title ? titleId : undefined}>
      {chart.title && <figcaption id={titleId} className="chart__title">{chart.title}</figcaption>}
      {chart.type === 'pie' ? <Pie chart={chart} /> : <Plot chart={chart} labelledBy={chart.title ? titleId : undefined} />}
    </figure>
  )
}

/** Parts of a whole. The list beside it names every part with its value: it is the legend and the text alternative in one. */
function Pie({ chart }: { chart: ChartSpec }) {
  const lang = useLang()
  const t = useT()
  const [active, setActive] = useState<number | null>(null)
  const id = useId()
  const marks = useChartMarks() ? id : undefined
  const parts = slices(chart)
  const total = parts.reduce((sum, p) => sum + p.value, 0)
  const R = 80, r = 48
  let angle = -Math.PI / 2
  const at = (a: number, radius: number) => `${(100 + radius * Math.cos(a)).toFixed(2)},${(100 + radius * Math.sin(a)).toFixed(2)}`
  return (
    <div className="chart__pie">
      <svg viewBox="0 0 200 200" width={180} height={180} aria-hidden>
        {marks && <ChartPatterns id={marks} />}
        {parts.length === 1 ? (
          <circle cx={100} cy={100} r={(R + r) / 2} fill="none" stroke={color(0)} strokeWidth={R - r} />
        ) : parts.map((p, i) => {
          const from = angle, to = (angle += (p.value / total) * 2 * Math.PI)
          const large = to - from > Math.PI ? 1 : 0
          const slice = {
            d: `M${at(from, R)} A${R},${R} 0 ${large} 1 ${at(to, R)} L${at(to, r)} A${r},${r} 0 ${large} 0 ${at(from, r)} Z`,
            className: 'chart__slice',
            opacity: active === null || active === i ? 1 : 0.35,
          }
          return (
            <g key={i} onPointerEnter={() => setActive(i)} onPointerLeave={() => setActive(null)}>
              <path {...slice} fill={color(i)} />
              {marks && patternOf(marks, i) && <path {...slice} fill={patternOf(marks, i)} />}
            </g>
          )
        })}
      </svg>
      <ul className="chart__parts">
        {parts.map((p, i) => (
          <li key={i} className={active === i ? 'is-active' : undefined} onPointerEnter={() => setActive(i)} onPointerLeave={() => setActive(null)}>
            <ChartKey series={i} id={marks} />
            <span className="chart__part">{p.rest ? t('chatTools.diagram.others', { count: p.rest }) : p.label}</span>
            <span className="chart__value">{withUnit(p.value, chart.unit, lang)}</span>
            {chart.unit !== '%' && <span className="chart__share">{withUnit(Math.round((p.value / total) * 1000) / 10, '%', lang)}</span>}
          </li>
        ))}
      </ul>
    </div>
  )
}

const cut = (text: string, max: number) => {
  if (textWidth(text) * 0.9 <= max) return text
  let n = text.length
  while (n > 1 && textWidth(text.slice(0, n)) * 0.9 > max - 8) n--
  return `${text.slice(0, n).trimEnd()}…`
}

/** Bars, lines and areas. One tab stop: arrows go through the labels, the box shows all values there. */
function Plot({ chart, labelledBy }: { chart: ChartSpec; labelledBy?: string }) {
  const t = useT()
  const lang = useLang()
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(560)
  const [active, setActive] = useState<number | null>(null)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => el.clientWidth && setWidth(el.clientWidth)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const { labels, series, type } = chart
  const id = useId()
  const marks = useChartMarks() && series.length > 1 ? id : undefined
  const n = labels.length
  const widest = Math.max(...labels.map((l) => textWidth(l) * 0.9))
  // names that do not fit below their bars go to the left of lying bars
  const lying = type === 'bar' && n <= 24 && widest > (width - 60) / n - 8
  const values = series.flatMap((s) => s.values.filter((v): v is number => v !== null))
  const low = Math.min(...values), high = Math.max(...values)
  // a bar and an area stand for a length: they start at zero. A line may start higher when its values lie close together.
  const near = type === 'line' && low > 0 && high - low < high * 0.3
  const scale = ticks(near ? low : Math.min(0, low), Math.max(near ? high : 0, high), lying && width < 420 ? 3 : 5)
  const from = scale[0], to = scale.at(-1)!
  const step = scale[1] - scale[0]
  const tick = (v: number) => formatted(v, lang, Math.max(Math.abs(from), Math.abs(to)) >= 10000 && step >= 100)
  const tickWidth = Math.max(...scale.map((v) => textWidth(tick(v)) * 0.9))

  const nameWidth = lying ? Math.min(widest, width * 0.38) : 0
  const left = Math.ceil((lying ? nameWidth : tickWidth) + 10)
  const right = lying ? Math.ceil(tickWidth / 2) + 4 : 8
  const perBar = lying ? Math.min(16, 40 / series.length) : 0
  const band = lying ? Math.max(28, series.length * (perBar + 2) + 12) : (width - left - right) / n
  const top = 10
  const plotH = lying ? band * n : 210
  const plotW = width - left - right
  const height = top + plotH + 26
  const along = (v: number) => (v - from) / (to - from)
  const y = (v: number) => top + plotH - along(v) * plotH
  const x = (v: number) => left + along(v) * plotW
  const middle = (i: number) => (lying ? top : left) + band * (i + 0.5)
  const zero = Math.min(Math.max(0, from), to)
  const every = lying ? 1 : Math.max(1, Math.ceil((widest + 12) / band))

  const find = (e: PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    const pos = lying ? e.clientY - rect.top - top : e.clientX - rect.left - left
    setActive(Math.min(n - 1, Math.max(0, Math.floor(pos / band))))
  }
  const onKeyDown = (e: KeyboardEvent) => {
    const now = active ?? -1
    const next = {
      ArrowRight: Math.min(n - 1, now + 1), ArrowDown: Math.min(n - 1, now + 1),
      ArrowLeft: Math.max(0, now - 1), ArrowUp: Math.max(0, now - 1), Home: 0, End: n - 1,
    }[e.key]
    if (next !== undefined) {
      e.preventDefault()
      setActive(next)
    } else if (e.key === 'Escape' && active !== null) {
      e.stopPropagation()
      setActive(null)
    }
  }

  const bars = () => {
    const size = lying ? perBar : Math.min(24, Math.max(1, (band * 0.72) / series.length - 2))
    const all = series.length * (size + 2) - 2
    return labels.flatMap((_, i) => series.map((s, k) => {
      const v = s.values[i]
      if (v === null) return null
      const start = middle(i) - all / 2 + k * (size + 2)
      const a = lying ? x(zero) : y(zero), b = lying ? x(v) : y(v)
      const shape = { d: bar(start, size, a, b, lying), opacity: active === null || active === i ? 1 : 0.45 }
      return <g key={`${i}.${k}`}>
        <path {...shape} fill={color(k)} />
        {marks && patternOf(marks, k) && <path {...shape} fill={patternOf(marks, k)} />}
      </g>
    }))
  }
  const lines = () => series.map((s, k) => {
    const runs: [number, number][][] = [[]]
    s.values.forEach((v, i) => (v === null ? runs.push([]) : runs.at(-1)!.push([middle(i), y(v)])))
    return (
      <g key={k}>
        {runs.filter((r) => r.length).map((r, i) => {
          const d = `M${r.map((p) => p.map((c) => c.toFixed(1)).join(',')).join('L')}`
          return (
            <g key={i}>
              {type === 'area' && <path d={`${d}L${r.at(-1)![0]},${y(zero)}L${r[0][0]},${y(zero)}Z`} fill={color(k)} opacity={0.12} />}
              {r.length > 1 && <path d={d} fill="none" stroke={color(k)} strokeWidth={2} strokeLinejoin="round" strokeLinecap={marks ? 'butt' : 'round'} strokeDasharray={marks && dashOf(k)} />}
              {(n <= 12 || r.length === 1) && r.map(([cx, cy], j) => <circle key={j} cx={cx} cy={cy} r={4} fill={color(k)} stroke="var(--bg)" strokeWidth={2} />)}
            </g>
          )
        })}
        {active !== null && s.values[active] !== null && <circle cx={middle(active)} cy={y(s.values[active]!)} r={5} fill={color(k)} stroke="var(--bg)" strokeWidth={2} />}
      </g>
    )
  })

  const tipLeft = active === null ? 0 : lying ? left + plotW / 2 : middle(active)
  return (
    <>
      {series.length > 1 && (
        <ul className="chart__legend">
          {series.map((s, k) => (
            <li key={k}>
              <ChartKey series={k} line={type === 'line' || (type === 'area' && !!marks)} id={marks} />
              {s.name || t('chatTools.diagram.series', { n: k + 1 })}
            </li>
          ))}
        </ul>
      )}
      {(chart.unit || (series.length === 1 && series[0].name)) && (
        <p className="chart__unit">{[series.length === 1 && series[0].name, chart.unit].filter(Boolean).join(' · ')}</p>
      )}
      <div
        ref={box}
        className="chart__plot"
        role="group"
        tabIndex={0}
        aria-roledescription={t('chatTools.diagram.chart')}
        aria-label={labelledBy ? undefined : t('chatTools.diagram.chart')}
        aria-labelledby={labelledBy}
        onKeyDown={onKeyDown}
        onBlur={() => setActive(null)}
      >
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden onPointerMove={find} onPointerDown={find} onPointerLeave={() => setActive(null)}>
          {marks && <ChartPatterns id={marks} />}
          {scale.map((v) => (
            <g key={v}>
              <line className={v === 0 ? 'chart__zero' : 'chart__grid'} {...(lying ? { x1: x(v), x2: x(v), y1: top, y2: top + plotH } : { x1: left, x2: width - right, y1: y(v), y2: y(v) })} />
              <text className="chart__tick" {...(lying ? { x: x(v), y: top + plotH + 18, textAnchor: 'middle' } : { x: left - 8, y: y(v) + 4, textAnchor: 'end' })}>{tick(v)}</text>
            </g>
          ))}
          {active !== null && !lying && type !== 'bar' && <line className="chart__cross" x1={middle(active)} x2={middle(active)} y1={top} y2={top + plotH} />}
          {type === 'bar' ? bars() : lines()}
          {labels.map((l, i) => lying ? (
            <text key={i} className="chart__tick" x={left - 8} y={middle(i) + 4} textAnchor="end">{cut(l, nameWidth)}</text>
          ) : i % every === 0 && (
            <text key={i} className="chart__tick" x={Math.min(Math.max(middle(i), textWidth(cut(l, 160)) * 0.45), width - textWidth(cut(l, 160)) * 0.45)} y={top + plotH + 18} textAnchor="middle">{cut(l, 160)}</text>
          ))}
        </svg>
        {active !== null && (
          <div
            className="chart__tip"
            style={{ top: lying ? middle(active) + band / 2 : top, left: tipLeft, transform: lying ? 'translateX(-50%)' : tipLeft > width / 2 ? 'translateX(calc(-100% - 12px))' : 'translateX(12px)' }}
            aria-hidden
          >
            <div className="chart__tip-label">{labels[active]}</div>
            {series.map((s, k) => (
              <div key={k} className="chart__tip-row">
                {series.length > 1 && <ChartKey series={k} line={!marks || type !== 'bar'} id={marks} />}
                <strong>{withUnit(s.values[active], chart.unit, lang)}</strong>
                {series.length > 1 && <span>{s.name || t('chatTools.diagram.series', { n: k + 1 })}</span>}
              </div>
            ))}
          </div>
        )}
        <span className="sr-only" role="status">
          {active === null ? '' : `${labels[active]}: ${series.map((s) => [series.length > 1 && s.name, withUnit(s.values[active], chart.unit, lang)].filter(Boolean).join(' ')).join(', ')}`}
        </span>
      </div>
    </>
  )
}

/** A bar from `a` (its foot) to `b`, round only at the end. */
function bar(start: number, size: number, a: number, b: number, lying: boolean): string {
  const r = Math.min(4, size / 2, Math.abs(b - a)), dir = b > a ? 1 : -1
  const p = (across: number, on: number) => (lying ? `${on.toFixed(1)},${across.toFixed(1)}` : `${across.toFixed(1)},${on.toFixed(1)}`)
  return `M${p(start, a)}L${p(start, b - dir * r)}Q${p(start, b)} ${p(start + r, b)}L${p(start + size - r, b)}Q${p(start + size, b)} ${p(start + size, b - dir * r)}L${p(start + size, a)}Z`
}

/* ---------- flowchart and sequence ---------- */

function Lines({ rows, x, y, anchor = 'middle', className = 'dia__text' }: { rows: string[]; x: number; y: number; anchor?: 'middle' | 'start'; className?: string }) {
  const first = y - ((rows.length - 1) * LINE_HEIGHT) / 2 + FONT * 0.35
  return (
    <text className={className} textAnchor={anchor}>
      {rows.map((r, i) => <tspan key={i} x={x} y={first + i * LINE_HEIGHT}>{r}</tspan>)}
    </text>
  )
}

/** Diagrams keep their size and scroll when they are wider than the answer; a little narrower still reads well. */
function Canvas({ width, height, label, children, text }: { width: number; height: number; label: string; children: ReactNode; text: ReactNode }) {
  return (
    <>
      <svg className="dia" viewBox={`0 0 ${width} ${height}`} style={{ width, minWidth: Math.min(width, width * 0.8), maxWidth: '100%' }} role="img" aria-label={label}>
        {children}
      </svg>
      <div className="sr-only">{text}</div>
    </>
  )
}

function outline({ shape, x, y, w, h }: PlacedNode): ReactNode {
  const l = x - w / 2, t = y - h / 2, r = x + w / 2, b = y + h / 2
  if (shape === 'circle') return <circle cx={x} cy={y} r={w / 2} />
  if (shape === 'diamond') return <polygon points={`${x},${t} ${r},${y} ${x},${b} ${l},${y}`} />
  if (shape === 'hexagon') return <polygon points={`${l + 12},${t} ${r - 12},${t} ${r},${y} ${r - 12},${b} ${l + 12},${b} ${l},${y}`} />
  if (shape === 'slant') return <polygon points={`${l + 10},${t} ${r},${t} ${r - 10},${b} ${l},${b}`} />
  if (shape === 'cylinder') {
    return (
      <>
        <path d={`M${l},${t + 7}A${w / 2},7 0 0 1 ${r},${t + 7}V${b - 7}A${w / 2},7 0 0 1 ${l},${b - 7}Z`} />
        <path d={`M${l},${t + 7}A${w / 2},7 0 0 0 ${r},${t + 7}`} fill="none" />
      </>
    )
  }
  return <rect x={l} y={t} width={w} height={h} rx={shape === 'round' ? Math.min(h / 2, 20) : 6} />
}

/** A soft curve through the points: it leaves and arrives along the direction of the chart. */
function curve(e: PlacedEdge, across: boolean): string {
  const p = e.points
  if (e.from === e.to) return `M${p[0]}C${p[1]} ${p[2]} ${p[3]}`
  let d = `M${p[0]}`
  for (let i = 1; i < p.length; i++) {
    const [x1, y1] = p[i - 1], [x2, y2] = p[i]
    d += across ? `C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}` : `C${x1},${(y1 + y2) / 2} ${x2},${(y1 + y2) / 2} ${x2},${y2}`
  }
  return d
}

function Heads({ id }: { id: string }) {
  return (
    <defs>
      <marker id={`${id}-arrow`} viewBox="0 0 10 10" refX={9} refY={5} markerWidth={8} markerHeight={8} markerUnits="userSpaceOnUse" orient="auto-start-reverse">
        <path className="dia__head" d="M0,0L10,5L0,10Z" />
      </marker>
      <marker id={`${id}-open`} viewBox="0 0 10 10" refX={9} refY={5} markerWidth={8} markerHeight={8} markerUnits="userSpaceOnUse" orient="auto-start-reverse">
        <path className="dia__line" d="M1,1L9,5L1,9" />
      </marker>
      <marker id={`${id}-cross`} viewBox="0 0 10 10" refX={8} refY={5} markerWidth={9} markerHeight={9} markerUnits="userSpaceOnUse" orient="auto">
        <path className="dia__line" d="M1,1L9,9M9,1L1,9" />
      </marker>
    </defs>
  )
}

function FlowView({ flow }: { flow: PlacedFlow }) {
  const t = useT()
  const id = useId()
  const names = useMemo(() => new Map(flow.nodes.map((n) => [n.id, n.text.replace(/\n/g, ' ')])), [flow])
  return (
    <Canvas
      width={flow.width}
      height={flow.height}
      label={t('chatTools.diagram.flow', { count: flow.nodes.length })}
      text={
        <ul>
          {flow.edges.map((e, i) => <li key={i}>{t(e.text ? 'chatTools.diagram.stepNamed' : 'chatTools.diagram.step', { from: names.get(e.from)!, to: names.get(e.to)!, text: e.text })}</li>)}
          {flow.edges.length === 0 && flow.nodes.map((n) => <li key={n.id}>{names.get(n.id)}</li>)}
        </ul>
      }
    >
      <Heads id={id} />
      {flow.edges.map((e, i) => (
        <path
          key={i}
          className={`dia__line dia__line--${e.line}`}
          d={curve(e, flow.across)}
          markerEnd={e.end ? `url(#${id}-arrow)` : undefined}
          markerStart={e.start ? `url(#${id}-arrow)` : undefined}
        />
      ))}
      {flow.edges.map((e, i) => e.rows.length > 0 && <Lines key={i} rows={e.rows} x={e.at[0]} y={e.at[1]} className="dia__text dia__text--edge" />)}
      {flow.nodes.map((n) => (
        <g key={n.id}>
          <g className="dia__node">{outline(n)}</g>
          <Lines rows={n.rows} x={n.x} y={n.shape === 'cylinder' ? n.y + 5 : n.y} />
        </g>
      ))}
    </Canvas>
  )
}

function SequenceView({ sequence: s }: { sequence: PlacedSequence }) {
  const t = useT()
  const id = useId()
  const names = new Map(s.people.map((p) => [p.id, p.rows.join(' ')]))
  return (
    <Canvas
      width={s.width}
      height={s.height}
      label={s.title || t('chatTools.diagram.sequence', { names: [...names.values()].join(', ') })}
      text={
        <ol>
          {s.items.map((i, k) => (
            <li key={k}>
              {i.kind === 'message' ? t(i.text ? 'chatTools.diagram.stepNamed' : 'chatTools.diagram.step', { from: names.get(i.from)!, to: names.get(i.to)!, text: i.text }) : i.kind === 'note' ? i.text : [i.word, i.text, ...i.splits.map((x) => x.text)].filter(Boolean).join(', ')}
            </li>
          ))}
        </ol>
      }
    >
      <Heads id={id} />
      {s.title && <text className="dia__title" x={s.width / 2} y={18} textAnchor="middle">{s.title}</text>}
      {s.items.map((i, k) => i.kind === 'frame' && (
        <g key={k} className="dia__frame">
          <rect x={i.x} y={i.y} width={i.w} height={i.h} rx={6} />
          {i.splits.map((split, j) => <line key={j} x1={i.x} x2={i.x + i.w} y1={split.y} y2={split.y} />)}
        </g>
      ))}
      {s.people.map((p) => (
        <g key={p.id}>
          <line className="dia__life" x1={p.x} x2={p.x} y1={s.top + s.head} y2={s.height - 4} />
          <g className="dia__node"><rect x={p.x - p.w / 2} y={s.top} width={p.w} height={s.head} rx={6} /></g>
          <Lines rows={p.rows} x={p.x} y={s.top + s.head / 2} />
        </g>
      ))}
      {s.items.map((i, k) => {
        if (i.kind === 'frame') {
          return (
            <g key={k}>
              <text className="dia__text dia__text--edge" x={i.x + 10} y={i.y + 17}>
                <tspan className="dia__word">{t(`chatTools.diagram.frame.${i.word as 'loop'}`)}</tspan>
                {i.text && <tspan dx={8}>{i.text}</tspan>}
              </text>
              {i.splits.map((split, j) => <text key={j} className="dia__text dia__text--edge" x={i.x + 10} y={split.y + 17}>{split.text || t('chatTools.diagram.frame.else')}</text>)}
            </g>
          )
        }
        if (i.kind === 'note') {
          return (
            <g key={k}>
              <rect className="dia__note" x={i.x} y={i.y} width={i.w} height={i.h} rx={4} />
              <Lines rows={i.rows} x={i.x + i.w / 2} y={i.y + i.h / 2} />
            </g>
          )
        }
        const own = i.x1 === i.x2
        const end = i.head === 'none' ? undefined : `url(#${id}-${i.head})`
        const d = own ? `M${i.x1},${i.y}h28v18H${i.x1 + 1}` : `M${i.x1},${i.y}H${i.x2 + (i.x2 > i.x1 ? -1 : 1)}`
        return (
          <g key={k}>
            <path className={`dia__line dia__line--${i.dotted ? 'dotted' : 'solid'}`} d={d} markerEnd={end} />
            {i.rows.length > 0 && (own
              ? <Lines rows={i.rows} x={i.x1 + 36} y={i.y + 9} anchor="start" className="dia__text dia__text--edge" />
              : <Lines rows={i.rows} x={(i.x1 + i.x2) / 2} y={i.y - 5 - (i.rows.length * LINE_HEIGHT) / 2} className="dia__text dia__text--edge" />)}
          </g>
        )
      })}
    </Canvas>
  )
}
