/** Room around the pages of a Word file, in its own pixels (lib/docx.ts). */
const MARGIN = 16

export interface Fit {
  /** Of the whole frame. */
  scale: number
  /** How much smaller than that each page is. */
  pages: number[]
  /** Of the widest page with its margins, scaled. */
  width: number
}

/**
 * Without a chosen zoom the pages are as wide as the panel. The middle one of all widths counts, so one landscape
 * section does not make the others small: only its own pages get smaller (as pageScales does for a PDF).
 */
export function fitPages(widths: number[], zoom: number | null, room: number): Fit {
  const usual = [...widths].sort((a, b) => a - b)[(widths.length - 1) >> 1]
  const scale = zoom ?? (usual && room ? Math.min(2, room / (usual + 2 * MARGIN)) : 1)
  const pages = widths.map((w) => (zoom === null && room ? Math.min(1, (room / scale - 2 * MARGIN) / w) : 1))
  return { scale, pages, width: widths.reduce((most, w, i) => Math.max(most, (w * pages[i] + 2 * MARGIN) * scale), 0) }
}
