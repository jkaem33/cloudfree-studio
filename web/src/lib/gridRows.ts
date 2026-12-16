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
  const lines: number[][] = []
  let line: number[] = []
  let used = 0
  bases.forEach((b, i) => {
    const need = line.length ? used + gap + b : b
    // half a pixel of slack: the browser rounds the computed flex-basis
    if (line.length && need > width + 0.5) {
      lines.push(line)
      line = [i]
      used = b
    } else {
      line.push(i)
      used = need
    }
  })
  if (line.length) lines.push(line)
  if (lines.length < 2) return null
  const last = lines[lines.length - 1]
  const prev = lines[lines.length - 2]
  if (last.length !== 1 || prev.length < 3) return null
  const moved = prev[prev.length - 1]
  if (bases[moved] + gap + bases[last[0]] > width) return null
  return moved
}
