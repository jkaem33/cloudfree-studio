/** Where the pages of a PDF stand below each other, and which of them are worth drawing. */

export interface PageSize {
  /** At zoom 1, in CSS pixels. */
  w: number
  h: number
}

export const PAGE_GAP = 16

/**
 * Scale of every page. Without a chosen zoom the pages are as wide as the panel. The middle one of all widths counts,
 * so a few landscape pages do not make the others small: only they get smaller themselves.
 */
export function pageScales(sizes: PageSize[], zoom: number | null, width: number): number[] {
  if (zoom !== null || !width) return sizes.map(() => zoom ?? 1)
  const fit = (w: number) => Math.min(3, Math.max(0.1, (width - 2 * PAGE_GAP) / w))
  const usual = sizes.map((s) => s.w).sort((a, b) => a - b)[(sizes.length - 1) >> 1]
  return sizes.map((s) => fit(Math.max(usual, s.w)))
}

/** Top edge of every page, and below the last one the whole height. */
export function pageTops(sizes: PageSize[], scales: number[]): number[] {
  const tops = [PAGE_GAP]
  sizes.forEach((s, i) => tops.push(tops[i] + Math.round(s.h * scales[i]) + PAGE_GAP))
  return tops
}

/** Index of the page that stands at this height (the gap below a page belongs to it). */
export function pageAt(tops: number[], y: number): number {
  let low = 0
  let high = tops.length - 2
  while (low < high) {
    const mid = (low + high + 1) >> 1
    if (tops[mid] <= y) low = mid
    else high = mid - 1
  }
  return low
}

/** First and last page to keep drawn: what is visible, and one page more on each side. */
export function pagesNear(tops: number[], scrollTop: number, height: number): [number, number] {
  const last = tops.length - 2
  return [Math.max(0, pageAt(tops, scrollTop) - 1), Math.min(last, pageAt(tops, scrollTop + height) + 1)]
}

/** Browsers refuse a canvas above a certain size (Safari: 16.7 million pixels): then it gets less sharp instead. */
const MAX_PIXELS = 16_000_000
export function sharpness(width: number, height: number, ratio: number): number {
  return Math.min(ratio, Math.sqrt(MAX_PIXELS / Math.max(1, width * height)))
}

export const ZOOMS = [0.5, 0.67, 0.8, 1, 1.25, 1.5, 2, 3]
/** The next step up or down from any zoom, also from a fitted one. */
export function nextZoom(zoom: number, step: 1 | -1): number {
  const found = step > 0 ? ZOOMS.find((z) => z > zoom * 1.01) : [...ZOOMS].reverse().find((z) => z < zoom * 0.99)
  return found ?? zoom
}
