// @vitest-environment jsdom
import { act, useState } from 'react'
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
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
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

it('keeps saying that a loop was stopped until the page starts again', () => {
  const fix = vi.fn()
  act(() => root.render(<HtmlRun code="<p>hi" onStop={() => {}} onError={fix} />))
  const inside = frame()!.contentWindow
  tells(inside, { preview: 'alert', text: 'before' })
  tells(inside, { preview: 'loop' })
  expect(status()).toBe('A part of the page ran without end. Studio stopped it.')
  tells(inside, { preview: 'alert', text: 'after' })
  expect(status()).toBe('A part of the page ran without end. Studio stopped it. The page says: after')
  tells(inside, { preview: 'error', text: 'x is not defined' })
  expect(status()).toBe('A part of the page ran without end. Studio stopped it. The page reports an error: x is not defined')
  act(() => button('Ask the model to fix it')!.click())
  expect(fix).toHaveBeenCalledWith('x is not defined')
  act(() => button('Start again')!.click())
  expect(status()).toContain('Runs sealed off')
})

it('says it plainly when the browser hides what went wrong', () => {
  act(() => root.render(<HtmlRun code="<p>hi" onStop={() => {}} onError={() => {}} />))
  tells(frame()!.contentWindow, { preview: 'error', text: 'Script error.' })
  expect(status()).toBe('The page reports an error. This browser hides the details.')
  expect(button('Ask the model to fix it')).toBeDefined()
  tells(frame()!.contentWindow, { preview: 'error', text: 'Script error. (more)' })
  expect(status()).toBe('The page reports an error: Script error. (more)')
})

it('starts only after a click, and closing takes the frame away', () => {
  act(() => root.render(<Markdown text={'```html\n<script>while(true){}</script>\n```'} />))
  expect(host.querySelector('iframe[src]')).toBeNull()
  act(() => button('Run')!.click())
  expect(host.querySelector('iframe[src="/api/preview/page"]')).not.toBeNull()
  act(() => button('Close')!.click())
  expect(host.querySelector('iframe[src]')).toBeNull()
})

const status = () => host.querySelector('[role=status]')!.textContent
/** The pages the frame of now gets. */
function given() {
  const pages: string[] = []
  vi.spyOn(frame()!.contentWindow!, 'postMessage').mockImplementation((page: unknown) => { pages.push(String(page)) })
  return pages
}
const ready = () => tells(frame()!.contentWindow, { preview: 'ready' })

it('starts a page anew that loads itself again, and keeps the keys in it', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(50_000)
  act(() => root.render(<HtmlRun code="<p>game" onStop={() => {}} />))
  const first = frame()!, old = first.contentWindow
  ready()
  first.focus()
  now.mockReturnValue(55_000)
  tells(old, { preview: 'gone' })
  expect(frame()).not.toBe(first)
  expect(document.activeElement).toBe(frame())
  expect(status()).toContain('started it anew')
  const pages = given()
  ready()
  expect(pages).toHaveLength(1)
  expect(pages[0]).toContain('<p>game')
  // the frame that is gone has no say any more
  tells(old, { preview: 'error', text: 'late' })
  expect(status()).not.toContain('late')
})

it('starts a page anew whose last words come without a sender, because its window is gone by then', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(50_000)
  act(() => root.render(<HtmlRun code="<p>game" onStop={() => {}} />))
  const first = frame()!, name = first.name
  ready()
  now.mockReturnValue(55_000)
  tells(null, { preview: 'gone', from: 'another frame' })
  tells(null, { preview: 'error', text: 'x', from: name })
  expect(frame()).toBe(first)
  expect(status()).toContain('Runs sealed off')
  tells(null, { preview: 'gone', from: name })
  const second = frame()!
  expect(second).not.toBe(first)
  expect(status()).toContain('started it anew')
  tells(null, { preview: 'gone', from: name })
  expect(frame()).toBe(second)
})

it('ends a page that leaves at once, or asks for itself again and again', () => {
  vi.spyOn(Date, 'now').mockReturnValue(50_000)
  for (const preview of ['gone', 'ready']) {
    act(() => root.render(<HtmlRun key={preview} code="<p>hi" onStop={() => {}} />))
    const pages = given(), inside = frame()!.contentWindow
    for (let i = 0; i < 5; i++) tells(inside, { preview: i ? preview : 'ready' })
    expect(pages).toHaveLength(1)
    expect(frame()).toBeNull()
    expect(status()).toContain('Studio stopped it')
    act(() => button('Start again')!.click())
    expect(frame()).not.toBeNull()
    expect(status()).toContain('Runs sealed off')
  }
})

it('takes the frame of a page away that floods Studio with messages', () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(50_000)
  act(() => root.render(<HtmlRun code="<p>hi" onStop={() => {}} />))
  const inside = frame()!.contentWindow
  // many over a longer time are no harm: a page may have an error in every picture it draws
  for (let i = 0; i < 1000; i++) {
    now.mockReturnValue(50_000 + i * 10)
    tells(inside, { preview: 'error', text: 'x' })
  }
  expect(frame()).not.toBeNull()
  for (let i = 0; i < 300; i++) tells(inside, i % 2 ? 'anything' : { preview: 'alert', text: 'x' })
  expect(frame()).toBeNull()
  expect(status()).toContain('too many messages')
})

it('runs other code only after a click of its own', () => {
  const show = (code: string) => act(() => root.render(<HtmlRun code={code} onStop={() => {}} />))
  show('<p>old')
  const first = frame()
  show('<p>new')
  expect(frame()).toBe(first)
  expect(status()).toContain('The code has changed')
  let pages = given()
  ready()
  expect(pages[0]).toContain('<p>old')
  act(() => button('Start again')!.click())
  expect(frame()).not.toBe(first)
  expect(status()).not.toContain('The code has changed')
  pages = given()
  ready()
  expect(pages[0]).toContain('<p>new')
})

it('takes the text of the editor with the click on "Start again"', () => {
  function Editor() {
    const [code, setCode] = useState('<p>one')
    return <HtmlRun code={code} onStop={() => {}} onAgain={() => setCode('<p>two')} />
  }
  act(() => root.render(<Editor />))
  act(() => button('Start again')!.click())
  const pages = given()
  ready()
  expect(pages[0]).toContain('<p>two')
  expect(status()).toContain('Runs sealed off')
})

it('does not start a page that comes where another one ran before', () => {
  const show = (lang: string, code: string) => act(() => root.render(<Markdown text={'```' + lang + '\n' + code + '\n```'} />))
  show('html', '<p>one')
  act(() => button('Run')!.click())
  expect(host.querySelector('iframe[src]')).not.toBeNull()
  show('css', 'p { color: red }')
  show('html', '<p>two')
  expect(host.querySelector('iframe[src]')).toBeNull()
  expect(button('Run')!.getAttribute('aria-pressed')).toBe('false')
})
