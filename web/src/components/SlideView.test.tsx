// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Slides } from '../api/share'
import SlideView from './SlideView'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const point = (text: string, level = 0, bullet = true) => ({ text, level, bullet })
const DATA: Slides = {
  total: 3,
  slides: [
    { n: 1, title: 'The move', blocks: [point('For the team', 0, false)], pictures: 0, notes: '' },
    { n: 2, title: 'Costs', blocks: [point('Rent'), point('Per month', 1), { rows: [['Item', 'New'], ['Rent', '2,400']] }, point('Power')], pictures: 2, notes: 'Say the number first.', hidden: true },
    { n: 3, title: '', blocks: [], pictures: 1, notes: '' },
  ],
}

let host: HTMLElement
let root: Root
let seen: (() => void)[]
const onPage = vi.fn()
const onPages = vi.fn()
const draw = (data: Slides, page: number | null = null) =>
  act(() => root.render(<SlideView data={data} jump={{ page, marked: true } as Parameters<typeof SlideView>[0]['jump']} onPage={onPage} onPages={onPages} />))

beforeEach(() => {
  onPage.mockClear()
  onPages.mockClear()
  seen = []
  vi.stubGlobal('IntersectionObserver', class {
    constructor(private readonly tell: (e: { isIntersecting: boolean }[]) => void) {}
    observe() { seen.push(() => this.tell([{ isIntersecting: true }])) }
    disconnect() {}
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('shows title, points, tables and notes of each slide', () => {
  draw(DATA)
  expect(onPages).toHaveBeenCalledWith(3)
  const [first, second, third] = host.querySelectorAll('section')
  expect(first.querySelector('h3')!.textContent).toBe('The move')
  expect(first.querySelector('ul')).toBeNull()
  // a table splits the list, the points before it are one
  expect([...second.querySelectorAll('ul')].map((l) => l.children.length)).toEqual([2, 1])
  expect(second.querySelector('th[scope=col]')!.textContent).toBe('Item')
  expect(second.textContent).toContain('Hidden when presenting')
  expect(second.textContent).toContain('2 pictures are not shown here.')
  expect(second.querySelector('.sv-notes')!.textContent).toContain('Say the number first.')
  expect(third.textContent).toContain('No text on this slide.')
  expect(host.querySelector('.sv-foot')!.textContent).toContain('show how they look')
})

it('goes to a slide and marks it, also when the list does not scroll', () => {
  draw(DATA, 2)
  expect(onPage).toHaveBeenLastCalledWith(2)
  expect(host.querySelector('.is-target')!.getAttribute('data-page')).toBe('2')
})

it('says that only the first slides of a long file are there', () => {
  draw({ ...DATA, total: 900 })
  expect(host.querySelector('.sv-foot')!.textContent).toBe('Only the first 3 of 900 slides are shown here.')
})

const cells = () => host.querySelectorAll('td, th').length
const pages = () => [...host.querySelectorAll('[data-page]')].map((s) => Number(s.getAttribute('data-page')))
const slide = (n: number, rows: number, columns: number) => ({ n, title: `Slide ${n}`, blocks: rows ? [{ rows: Array.from({ length: rows }, (_, i) => Array.from({ length: columns }, () => i ? '' : 'x')) }] : [], pictures: 0, notes: '' })

it('draws a huge table in steps while somebody scrolls, and never more columns than a chart can have', () => {
  draw({ total: 2, slides: [slide(1, 60_000, 9), slide(2, 0, 0)] })
  expect(cells()).toBeGreaterThan(3000)
  expect(cells()).toBeLessThan(5000)
  expect(host.querySelector('.sv-foot')).toBeNull()
  const before = cells()
  act(() => seen.at(-1)!())
  expect(cells()).toBeGreaterThan(before)
  expect(cells()).toBeLessThan(10_000)
  draw({ total: 1, slides: [slide(1, 2, 1_000_000)] })
  expect(cells()).toBe(2 * 301)
  expect(host.querySelector('tr')!.lastElementChild!.textContent).toBe('…')
})

it('ends the steps with the last slide', () => {
  draw({ total: 3, slides: [slide(1, 500, 9), slide(2, 400, 9), slide(3, 0, 0)] })
  expect(pages()).toEqual([1])
  while (host.querySelector('.sv-end')) act(() => seen.at(-1)!())
  expect(pages()).toEqual([1, 2, 3])
  expect(cells()).toBe(900 * 9)
  expect(host.querySelector('.sv-foot')).not.toBeNull()
})

it('jumps to a slide that is not drawn yet, and offers the way back when much lies before it', () => {
  const near = { total: 50, slides: Array.from({ length: 50 }, (_, i) => slide(i + 1, 30, 9)) }
  draw(near, 40)
  expect(onPage).toHaveBeenLastCalledWith(40)
  expect(pages()[0]).toBe(1)
  expect(pages()).toContain(41)
  // the next step of the list does not jump again
  onPage.mockClear()
  act(() => seen.at(-1)!())
  expect(onPage).not.toHaveBeenCalled()

  draw({ total: 4, slides: [slide(1, 5, 9), slide(2, 30_000, 9), slide(3, 5, 9), slide(4, 5, 9)] }, 4)
  expect(onPage).toHaveBeenLastCalledWith(4)
  expect(pages()).toEqual([3, 4])
  const back = [...host.querySelectorAll('button')].find((b) => b.textContent === 'Show earlier slides')!
  act(() => back.click())
  expect(onPage).toHaveBeenLastCalledWith(2)
  expect(pages()).toEqual([1, 2])
  expect(cells()).toBeLessThan(10_000)
  expect(document.activeElement).toBe(host.querySelector('.sv'))
})
