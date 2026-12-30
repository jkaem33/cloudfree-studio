// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { HtmlRun } from './HtmlRun'
import { Markdown } from './Markdown'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals() })
const frame = () => host.querySelector('iframe')
const button = (text: string) => [...host.querySelectorAll('button')].find(b => b.textContent!.trim() === text)

function tells(source: Window | null, data: unknown) {
  act(() => { window.dispatchEvent(new MessageEvent('message', { data, source })) })
}

it('seals the frame: scripts, but no origin, no popups, no way to the window around it', () => {
  act(() => root.render(<HtmlRun code="<p>hi" onStop={() => {}} />))
  expect(frame()!.getAttribute('sandbox')).toBe('allow-scripts allow-forms')
  // its own address with its own policy; a srcdoc would have the policy of Studio
  expect(frame()!.getAttribute('src')).toBe('/api/preview/page')
  expect(frame()!.hasAttribute('srcdoc')).toBe(false)
  expect(frame()!.hasAttribute('allow')).toBe(false)
})

it('hands the page over once, to the frame only, with a policy inside too', () => {
  act(() => root.render(<HtmlRun code="<p>hi" onStop={() => {}} />))
  const inside = frame()!.contentWindow!
  const post = vi.spyOn(inside, 'postMessage').mockImplementation(() => {})
  tells(window, { preview: 'ready' })
  expect(post).not.toHaveBeenCalled()
  tells(inside, { preview: 'ready' })
  expect(post).toHaveBeenCalledOnce()
  expect(post.mock.calls[0][0]).toContain("default-src 'none'")
  expect(post.mock.calls[0][0]).toContain('<p>hi')
})

it('shows an error of the page as text, and only from its own frame', () => {
  const fix = vi.fn()
  act(() => root.render(<HtmlRun code="<p>hi" onStop={() => {}} onError={fix} />))
  tells(window, { preview: 'error', text: 'forged' })
  expect(host.textContent).not.toContain('forged')
  tells(frame()!.contentWindow, { preview: 'error', text: '<b>x</b> is not defined' })
  expect(host.querySelector('[role=status]')!.textContent).toContain('<b>x</b> is not defined')
  act(() => button('Ask the model to fix it')!.click())
  expect(fix).toHaveBeenCalledWith('<b>x</b> is not defined')
})

it('starts only after a click, and closing takes the frame away', () => {
  act(() => root.render(<Markdown text={'```html\n<script>while(true){}</script>\n```'} />))
  expect(host.querySelector('iframe[src]')).toBeNull()
  act(() => button('Run')!.click())
  expect(host.querySelector('iframe[src="/api/preview/page"]')).not.toBeNull()
  act(() => button('Close')!.click())
  expect(host.querySelector('iframe[src]')).toBeNull()
})
