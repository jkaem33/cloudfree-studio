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
const onPage = vi.fn()
const onPages = vi.fn()
const draw = (data: Slides, page: number | null = null) =>
  act(() => root.render(<SlideView data={data} jump={{ page, marked: true } as Parameters<typeof SlideView>[0]['jump']} onPage={onPage} onPages={onPages} />))

beforeEach(() => {
  onPage.mockClear()
  onPages.mockClear()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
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
