// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import DocumentFrame from './DocumentFrame'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const PAGES = [800, 800, 1100, 800]
const tooMuch = vi.hoisted(() => ({ count: 0 }))
vi.mock('../lib/docx', () => ({
  docxFrame: async () => ({
    html: '<body></body>', fonts: [], lost: 0,
    fill: async (doc: Document) => {
      // jsdom has no layout, and the frame has elements of its own window
      const proto = (doc.defaultView as Window & typeof globalThis).HTMLElement.prototype
      Object.defineProperty(proto, 'offsetWidth', { get(this: HTMLElement) { return Number(this.title) } })
      Object.defineProperty(proto, 'offsetHeight', { get: () => 1000 })
      doc.body.innerHTML = PAGES.map((w) => `<section class="docx" title="${w}"></section>`).join('')
      return tooMuch.count
    },
  }),
}))

let host: HTMLDivElement
let root: Root
const bytes = new ArrayBuffer(1)
const onZoom = vi.fn()
const onLost = vi.fn()
const onError = vi.fn()
const settle = () => act(async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 5)) })
const render = async (zoom: number | null) => {
  act(() => root.render(<DocumentFrame bytes={bytes} kind="docx" zoom={zoom} onZoom={onZoom} onError={onError} onLost={onLost} selectable />))
  await settle()
}
/** jsdom loads no `srcdoc`, and says so before anybody listens. */
const open = async () => {
  await render(null)
  act(() => { host.querySelector('iframe')!.dispatchEvent(new Event('load')) })
  await settle()
}
const pages = () => [...host.querySelector('iframe')!.contentDocument!.querySelectorAll<HTMLElement>('section')]
const box = () => host.querySelector<HTMLElement>('.dp-scroll')!

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(416)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  tooMuch.count = 0
  vi.clearAllMocks()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('keeps portrait pages as wide as the panel beside a landscape one, and zooms around the middle', async () => {
  await open()
  expect(onError).not.toHaveBeenCalled()
  expect(onZoom).toHaveBeenLastCalledWith(0.5)
  expect(pages().map((p) => p.style.transform)).toEqual(['', '', expect.stringMatching(/^scale\(0\.727/), ''])
  await render(1)
  expect(pages().map((p) => p.style.transform)).toEqual(['', '', '', ''])
  // 1100 and its margins are 1132 wide, 416 of them show
  expect(box().scrollLeft).toBe((1132 - 416) / 2)
  expect(onLost).not.toHaveBeenCalled()
})

it('says so when pictures were too much for the page', async () => {
  tooMuch.count = 2
  await open()
  expect(onLost).toHaveBeenCalledTimes(1)
})
