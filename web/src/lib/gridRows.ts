/**
 * The gallery's justified rows (flex-wrap, every tile at its own aspect ratio) can end with
 * one image alone in the last row. This mirrors the browser's line breaking: items go on a
 * line while their flex-basis plus gaps fit the width. If the last line holds a single item
 * and the line before has at least three, the last item of that line moves down: a break
 * before it gives two tiles in the last row instead of an orphan.
 *
 * Returns the index of the item that should start a new line, or null when nothing needs to move.
 */
export function orphanBreak(bases: number[], gap: number, width: number): number | null {
  if (!(width > 0) || bases.length < 4) return null
  const lines = breakLines(bases, gap, width)
  if (lines.length < 2) return null
  const last = lines[lines.length - 1]
  const prev = lines[lines.length - 2]
  if (last.end - last.start !== 1 || prev.end - prev.start < 3) return null
  const moved = prev.end - 1
  if (bases[moved] + gap + bases[last.start] > width) return null
  return moved
}

/**
 * Browsers round a flex-basis to 1/60 or 1/64 px, so a line may look a few hundredths too wide and still
 * fit. Not more: bases are often thirds of a pixel, and a line 0.33 px too wide does break.
 */
const SLACK = 0.05

export interface Line {
  /** Items start … end - 1. */
  start: number
  end: number
}

function breakLines(bases: number[], gap: number, width: number, breakAt: number | null = null): Line[] {
  const lines: Line[] = []
  let start = 0
  let used = 0
  bases.forEach((b, i) => {
    const need = i > start ? used + gap + b : b
    if (i > start && (i === breakAt || need > width + SLACK)) {
      lines.push({ start, end: i })
      start = i
      used = b
    } else used = need
  })
  if (bases.length) lines.push({ start, end: bases.length })
  return lines
}

export interface GridRow extends Line {
  top: number
  /** With the gap below the row. */
  height: number
}

/**
 * Every row of a day with its place and height, computed like the browser does it for
 * `.feed__grid`: tiles grow by 100 × their aspect ratio, and the empty `::after` takes nearly
 * all that is left of the last row. So rows far away need no tiles, only their height.
 */
export function gridRows(ratios: number[], basis: number, gap: number, width: number): { rows: GridRow[]; breakAt: number | null } {
  const bases = ratios.map((r) => r * basis)
  const breakAt = orphanBreak(bases, gap, width)
  let top = 0
  const rows = breakLines(bases, gap, width, breakAt).map((line, i, all): GridRow => {
    const sum = ratios.slice(line.start, line.end).reduce((a, r) => a + r, 0)
    const gaps = (line.end - line.start - 1) * gap
    const free = width - gaps - sum * basis
    // the ::after sits in the last row if its gap still fits, else in an empty line of its own
    const after = i === all.length - 1 && free - gap >= -SLACK
    const unit = after ? basis + ((free - gap) * 100) / (sum * 100 + 10000) : (width - gaps) / sum
    const row = { ...line, top, height: unit + gap }
    top += row.height
    return row
  })
  return { rows, breakAt }
}
