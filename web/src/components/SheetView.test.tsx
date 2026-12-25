// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Sheet, Sheets } from '../api/types'
import { setLang } from '../i18n'
import SheetView, { borders, columnName, columnNumbers, covered, lines } from './SheetView'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root
let seen: (() => void)[]
const row = (n: number, ...cells: Sheet['rows'][0]['cells']) => ({ n, height: null, cells })
const sheet = (more: Partial<Sheet> = {}): Sheet => ({ name: 'One', columns: [80, 60, 60], rows: [], truncated: false, gridlines: true, ...more })
const show = (data: Partial<Sheets>) => act(() => root.render(<SheetView data={{ sheets: [], styles: [], truncated: false, omitted: [], ...data }} />))

beforeEach(() => {
  setLang('en')
  seen = []
  vi.stubGlobal('IntersectionObserver', class {
    constructor(private readonly tell: (e: { isIntersecting: boolean }[]) => void) {}
    observe() { seen.push(() => this.tell([{ isIntersecting: true }])) }
    disconnect() {}
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('names columns as Excel does, hidden ones leave a gap', () => {
  expect([0, 25, 26, 701, 702].map(columnName)).toEqual(['A', 'Z', 'AA', 'ZZ', 'AAA'])
  expect(columnNumbers({ columns: [1, 1, 1], hidden_columns: [1] })).toEqual([0, 2, 3])
})

it('draws short gaps, joins long ones and keeps cells over several rows whole', () => {
  const all = lines({ rows: [row(2, { c: 0, text: 'a', s: null, rs: 3 }), row(200, { c: 0, text: 'b', s: null })] })
  expect(all.map((l) => [l.n, l.to])).toEqual([[1, undefined], [2, undefined], [3, 199], [200, undefined]])
  expect(all[1].cells[0].rs).toBe(2)
  expect(lines({ rows: [row(1), row(5)], hidden_rows: [[2, 3]] }).map((l) => l.n)).toEqual([1, 4, 5])
  expect([...covered(lines({ rows: [row(1, { c: 1, text: '', s: null, cs: 2, rs: 2 }), row(2)] }))[1].keys()]).toEqual([1, 2])
})

it('draws the line between two cells once, the stronger one, in the place of the grid line', () => {
  const thin = { w: 1, style: 'solid' as const, color: '#000000' }
  const thick = { ...thin, w: 2 }
  const styles = [{ border: { t: thin, r: thin, b: thin, l: thin } }, { border: { t: thin, l: thick } }]
  const edges = (...rows: Sheet['rows']) => {
    const all = lines({ rows })
    return borders(all, covered(all), styles).map((r) => Object.fromEntries(r))
  }
  const [head, next] = edges(row(1, { c: 0, text: 'a', s: 0 }, { c: 1, text: 'b', s: 1 }), row(2, { c: 0, text: 'c', s: 0 }))
  expect(head).toEqual({ 0: { t: thin, l: thin, r: thick, b: thin }, 1: { t: thin } })
  expect(next).toEqual({ 0: { l: thin, r: thin, b: thin } })
  // an empty cell takes the lines of its neighbours
  expect(edges(row(1), row(2, { c: 1, text: 'a', s: 0 }))).toEqual([{ 1: { b: thin } }, { 0: { r: thin }, 1: { r: thin, b: thin } }])
  // a merged title does not get a line in full width because of one cell below it
  expect(edges(row(1, { c: 0, text: 'title', s: null, cs: 3 }), row(2, { c: 1, text: 'a', s: 0 }))).toEqual([{}, { 0: { r: thin }, 1: { t: thin, r: thin, b: thin } }])
  expect(edges(row(1, { c: 0, text: 'title', s: 0, cs: 3 }), row(2, { c: 1, text: 'a', s: 0 }))[1][1]).toEqual({ r: thin, b: thin })
})

it('lets a long text run over empty cells, also beyond the last column', () => {
  show({ sheets: [sheet({ rows: [
    row(1, { c: 0, text: 'stops at the next one', s: null }, { c: 2, text: 'last column', s: null }),
    row(2, { c: 1, text: 'free', s: null }),
    row(3, { c: 2, text: 'wrapped', s: 0 }),
  ] })], styles: [{ wrap: true }] })
  expect([...host.querySelectorAll<HTMLElement>('.sheet__text')].map((e) => [e.textContent, e.style.width, e.classList.contains('is-open')])).toEqual([
    ['stops at the next one', '134px', false], ['last column', '54px', true], ['free', '114px', true],
  ])
})

it('shows styles, merged cells and what is missing, and never reads text as HTML', () => {
  show({
    sheets: [sheet({ truncated: true, rows: [row(1, { c: 0, text: '<img src=x onerror=alert(1)>', s: 0, cs: 2 }), row(2, { c: 2, text: '5', s: 1 })] })],
    styles: [{ bold: true, fill: '#ff0000', border: { b: { w: 2, style: 'solid', color: '#000000' } } }, { align: 'right' }],
    omitted: ['charts', 'images', 'conditional'],
  })
  const cell = host.querySelector<HTMLElement>('tbody td')!
  expect(host.querySelector('img')).toBeNull()
  expect(cell.textContent).toBe('<img src=x onerror=alert(1)>')
  expect([cell.getAttribute('colspan'), cell.style.fontWeight, cell.style.borderBottomWidth]).toEqual(['2', '700', '2px'])
  expect(host.querySelectorAll('tbody tr')[0].querySelectorAll('td')).toHaveLength(2)
  // no pale grid line on a fill
  expect([...host.querySelectorAll<HTMLElement>('tbody td')].map((td) => td.style.getPropertyValue('--cell-line'))).toEqual(['#ff0000', '', '', '', ''])
  expect(host.querySelector('.dp-note')!.textContent).toBe('Not shown here: charts, pictures, conditional formatting.The file is long. Only its first part is shown here.')
})

it('changes sheets with the arrow keys and says so in German too', () => {
  show({ sheets: [sheet({ rows: [row(1, { c: 0, text: 'first', s: null })] }), sheet({ name: 'Two', rows: [row(1, { c: 0, text: 'second', s: null })] })] })
  const tabs = () => [...host.querySelectorAll<HTMLElement>('[role=tab]')]
  act(() => void tabs()[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })))
  expect(document.activeElement).toBe(tabs()[1])
  expect(tabs().map((t) => t.getAttribute('aria-selected'))).toEqual(['false', 'true'])
  expect(host.querySelector('[role=tabpanel]')!.textContent).toContain('second')
  act(() => setLang('de'))
  expect(host.querySelector('[role=tablist]')!.getAttribute('aria-label')).toBe('Tabellenblätter')
})

it('adds the rows of a long sheet in steps', () => {
  show({ sheets: [sheet({ columns: Array(40).fill(50), rows: Array.from({ length: 250 }, (_, i) => row(i + 1, { c: 0, text: `r${i}`, s: null })) })] })
  const count = () => host.querySelectorAll('tbody tr').length
  expect(count()).toBe(100)
  act(() => seen.at(-1)!())
  act(() => seen.at(-1)!())
  expect(count()).toBe(250)
})
