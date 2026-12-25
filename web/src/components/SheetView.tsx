import { memo, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { Sheet, SheetCell, SheetStyle, Sheets } from '../api/types'
import { useT } from '../i18n'
import { cx } from './ui'

/** Cells that are added at once: a long sheet grows while somebody scrolls. */
const STEP = 4000
/** Empty rows are not in the data. Up to this many in a row are drawn, more become one line. */
const GAP = 60
const ROW_HEIGHT = 20
const HEAD_WIDTH = 48

/** 0 = A, 25 = Z, 26 = AA */
export function columnName(index: number): string {
  let name = ''
  for (let n = index + 1; n > 0; n = Math.floor((n - 1) / 26)) name = String.fromCharCode(65 + ((n - 1) % 26)) + name
  return name
}

export interface Line {
  n: number
  /** Last row of a long empty stretch that starts at `n`. */
  to?: number
  height: number | null
  cells: SheetCell[]
}

/** The rows as they stand in the sheet, empty ones included: a cell over several rows needs them. */
export function lines({ rows, hidden_rows: hidden = [] }: Pick<Sheet, 'rows' | 'hidden_rows'>): Line[] {
  const out: Line[] = []
  const count = (from: number, to: number) =>
    hidden.reduce((n, [a, b]) => n - Math.max(0, Math.min(b, to) - Math.max(a, from) + 1), to - from + 1)
  let next = 1
  for (const row of rows) {
    if (count(next, row.n - 1) > GAP) out.push({ n: next, to: row.n - 1, height: null, cells: [] })
    else for (let n = next; n < row.n; n++) if (!hidden.some(([a, b]) => n >= a && n <= b)) out.push({ n, height: null, cells: [] })
    out.push(row)
    next = row.n + 1
  }
  // a cell over several rows that runs through such a line counts it once
  const span = (at: number, rs: number) => {
    let end = at
    for (let left = rs; left > 0 && end < out.length; end++) left -= count(out[end].n, out[end].to ?? out[end].n)
    return end - at
  }
  return out.map((line, i) =>
    line.cells.some((c) => c.rs) ? { ...line, cells: line.cells.map((c) => (c.rs ? { ...c, rs: span(i, c.rs) } : c)) } : line)
}

/** Position in the file of every visible column: hidden ones leave a gap in the letters, as in Excel. */
export function columnNumbers({ columns, hidden_columns: hidden = [] }: Pick<Sheet, 'columns' | 'hidden_columns'>): number[] {
  const out: number[] = []
  for (let n = 0; out.length < columns.length; n++) if (!hidden.includes(n)) out.push(n)
  return out
}

/** For every row the columns that a cell from above or from the left already covers, with that cell and its row. */
export function covered(all: Line[]): Map<number, [number, SheetCell]>[] {
  const out = all.map(() => new Map<number, [number, SheetCell]>())
  all.forEach((line, i) => {
    for (const cell of line.cells)
      for (let r = 0; r < (cell.rs ?? 1) && i + r < all.length; r++)
        for (let c = 0; c < (cell.cs ?? 1); c++) if (r || c) out[i + r].set(cell.c + c, [i, cell])
  })
  return out
}

type Borders = NonNullable<SheetStyle['border']>
type Border = Borders['t']
const thick = (b: Border) => (!b ? 0 : b.style === 'double' ? 3 : b.w)
const side = (b: Border) => (b ? `${thick(b)}px ${b.style} ${b.color}` : undefined)

/**
 * The lines of every cell. Between two cells there is only one, as in Excel, the stronger one: it stands at the right or
 * lower edge of the first of them, in the place of the grid line.
 */
export function borders(all: Line[], hidden: ReturnType<typeof covered>, styles: SheetStyle[]): Map<number, Borders>[] {
  const out = all.map(() => new Map<number, Borders>())
  const grid = all.map((line, i) => new Map([...hidden[i], ...line.cells.map((cell): [number, [number, SheetCell]] => [cell.c, [i, cell]])]))
  const put = (row: number, column: number, edge: keyof Borders, line: Border) => {
    const has = out[row].get(column)
    if (thick(line) > thick(has?.[edge])) out[row].set(column, { ...has, [edge]: line })
  }
  const lineOf = (cell: SheetCell) => (cell.s == null ? undefined : styles[cell.s]?.border)
  all.forEach((line, i) => {
    for (const cell of line.cells) {
      const own = lineOf(cell)
      if (!own) continue
      const { c, cs = 1, rs = 1 } = cell
      put(i, c, 'r', own.r)
      put(i, c, 'b', own.b)
      // its left and upper line belong to the cells before it, except where one of them is longer than this line
      for (let r = 0; own.l && r < rs && i + r < all.length; r++) {
        const [row, before] = grid[i + r].get(c - 1) ?? [i + r]
        if (c && (before?.rs ?? 1) <= rs) put(row, before?.c ?? c - 1, 'r', own.l)
        else if (!before || !lineOf(before)?.r) put(i, c, 'l', own.l)
      }
      for (let k = 0; own.t && k < cs; k++) {
        const [row, above] = grid[i - 1]?.get(c + k) ?? [i - 1]
        if (i && !all[i - 1].to && (above?.cs ?? 1) <= cs) put(row, above?.c ?? c + k, 'b', own.t)
        else if (!above || !lineOf(above)?.b) put(i, c, 't', own.t)
      }
    }
  })
  return out
}

function look(s: SheetStyle = {}, border: Borders = {}): React.CSSProperties & { '--cell-line'?: string } {
  return {
    '--cell-line': s.fill, // as in Excel: no grid line on a cell with a fill
    fontWeight: s.bold ? 700 : undefined,
    fontStyle: s.italic ? 'italic' : undefined,
    textDecoration: [s.underline && 'underline', s.strike && 'line-through'].filter(Boolean).join(' ') || undefined,
    color: s.color,
    background: s.fill,
    fontSize: s.size ? `${s.size}pt` : undefined,
    textAlign: s.align,
    verticalAlign: s.valign,
    paddingLeft: s.indent ? 3 + s.indent * 9 : undefined,
    borderTop: side(border.t),
    borderRight: side(border.r),
    borderBottom: side(border.b),
    borderLeft: side(border.l),
  }
}

const OMITTED = { charts: 'chat.docs.charts', images: 'chat.docs.pictures', conditional: 'chat.docs.conditional' } as const

/** The sheets of an Excel file as tables. */
export default function SheetView({ data }: { data: Sheets }) {
  const t = useT()
  const id = useId()
  const [open, setOpen] = useState(0)
  const tabs = useRef<(HTMLButtonElement | null)[]>([])
  const sheet = data.sheets[open]
  const missing = data.omitted.map((what) => t(OMITTED[what]))
  const go = (index: number) => {
    setOpen(index)
    tabs.current[index]?.focus()
  }
  return (
    <div className="sheets">
      {(missing.length > 0 || sheet?.truncated || data.truncated) && (
        <p className="dp-note" role="note">
          {missing.length > 0 && <span>{t('chat.docs.omitted', { what: missing.join(', ') })}</span>}
          {(sheet?.truncated || data.truncated) && <span>{t('chat.docs.sheetCut')}</span>}
        </p>
      )}
      {sheet ? <Table key={open} sheet={sheet} styles={data.styles} id={`${id}-panel`} tab={`${id}-${open}`} /> : <p className="dp-empty">{t('chat.docs.noSheets')}</p>}
      {data.sheets.length > 0 && (
        <div className="sheets__tabs" role="tablist" aria-label={t('chat.docs.sheets')}
          onKeyDown={(e) => {
            const last = data.sheets.length - 1
            const next = { ArrowRight: open === last ? 0 : open + 1, ArrowLeft: open === 0 ? last : open - 1, Home: 0, End: last }[e.key]
            if (next === undefined) return
            e.preventDefault()
            go(next)
          }}>
          {data.sheets.map((s, i) => (
            <button key={i} ref={(el) => { tabs.current[i] = el }} type="button" role="tab" id={`${id}-${i}`} aria-selected={i === open} aria-controls={`${id}-panel`}
              tabIndex={i === open ? 0 : -1} className={cx('sheets__tab', i === open && 'is-on')} onClick={() => setOpen(i)}>
              {s.name}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function Table({ sheet, styles, id, tab }: { sheet: Sheet; styles: SheetStyle[]; id: string; tab: string }) {
  const t = useT()
  const all = useMemo(() => lines(sheet), [sheet])
  const hidden = useMemo(() => covered(all), [all])
  const edges = useMemo(() => borders(all, hidden, styles), [all, hidden, styles])
  const step = Math.max(20, Math.round(STEP / Math.max(1, sheet.columns.length)))
  const [shown, setShown] = useState(step)
  const box = useRef<HTMLDivElement>(null)
  const end = useRef<HTMLDivElement>(null)
  const more = shown < all.length
  useEffect(() => {
    if (!more || !end.current) return
    // looks again after every step: a fast scroll can pass more than one
    const seen = new IntersectionObserver((e) => { if (e.some((x) => x.isIntersecting)) setShown((n) => n + step) }, { root: box.current, rootMargin: '1200px' })
    seen.observe(end.current)
    return () => seen.disconnect()
  }, [more, shown, step])
  const width = sheet.columns.reduce((sum, w) => sum + w, HEAD_WIDTH)
  return (
    <div className="dp-scroll sheet" ref={box} id={id} role="tabpanel" aria-labelledby={tab} tabIndex={0}>
      <table className={cx('sheet__table', sheet.gridlines && 'has-grid')} style={{ width }}>
        <colgroup>
          <col style={{ width: HEAD_WIDTH }} />
          {sheet.columns.map((w, i) => <col key={i} style={{ width: w }} />)}
        </colgroup>
        <thead>
          <tr>
            <td className="sheet__corner" />
            {columnNumbers(sheet).map((n) => <th key={n} scope="col">{columnName(n)}</th>)}
          </tr>
        </thead>
        <tbody>
          {all.slice(0, shown).map((line, i) => line.to
            ? <tr key={line.n}><th scope="row" className="sheet__gap">⋮</th><td className="sheet__gap" colSpan={sheet.columns.length}>{t('chat.docs.emptyRows', { from: String(line.n), to: String(line.to) })}</td></tr>
            : <Row key={line.n} line={line} hidden={hidden[i]} edges={edges[i]} columns={sheet.columns} styles={styles} />)}
        </tbody>
      </table>
      {more && <div ref={end} className="sheet__more" aria-hidden />}
    </div>
  )
}

const Row = memo(function Row({ line, hidden, edges, columns, styles }: { line: Line; hidden: Map<number, unknown>; edges: Map<number, Borders>; columns: number[]; styles: SheetStyle[] }) {
  const at = new Map(line.cells.map((c) => [c.c, c]))
  const cells = []
  for (let c = 0; c < columns.length; c++) {
    if (hidden.has(c)) continue
    const cell = at.get(c)
    if (!cell) {
      cells.push(<td key={c} style={look(undefined, edges.get(c))} />)
      continue
    }
    const style = cell.s == null ? undefined : styles[cell.s]
    let width: number | undefined
    let open = false
    if (cell.text && !style?.wrap && !cell.cs && (!style?.align || style.align === 'left')) {
      // as in Excel: a long text runs over the empty cells beside it, up to the next one with something in it
      width = columns[c] - 6
      let next = c + 1
      for (; next < columns.length && !at.get(next)?.text && !hidden.has(next); next++) width += columns[next]
      open = next === columns.length // nothing beside it: also beyond the last column
    }
    cells.push(
      <td key={c} colSpan={cell.cs} rowSpan={cell.rs} style={look(style, edges.get(c))} className={cx(style?.wrap && 'is-wrapped')}>
        {width ? <div className={cx('sheet__text', open && 'is-open')} style={{ width }}>{cell.text}</div> : cell.text}
      </td>,
    )
  }
  return (
    <tr style={{ height: line.height ?? ROW_HEIGHT }}>
      <th scope="row">{line.n}</th>
      {cells}
    </tr>
  )
})
