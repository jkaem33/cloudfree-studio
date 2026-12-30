// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { runStep } from '../lib/step'
import { CodeArea } from './CodeArea'
import { ToastProvider } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
vi.mock('../lib/step', async original => ({ ...await original<object>(), runStep: vi.fn() }))

const model = vi.mocked(runStep)
let host: HTMLElement
let root: Root
const perform = (task: (signal: AbortSignal) => Promise<void>) => task(new AbortController().signal)
const block = (search: string, replace: string) => `<<<<<<< SEARCH\n${search}\n=======\n${replace}\n>>>>>>> REPLACE`

beforeEach(async () => {
  vi.stubGlobal('confirm', () => true)
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  model.mockReset()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  await act(async () => root.render(<CodeArea busy={false} blocked={null} perform={perform} progress={() => {}} />))
})
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); localStorage.clear() })

const button = (text: string) => [...host.querySelectorAll('button')].find(b => b.textContent!.trim() === text)!
const click = (text: string) => act(async () => button(text).click())
const editor = () => host.querySelector<HTMLTextAreaElement>('.code-editor textarea')!.value
async function choose(...files: [string, string][]) {
  const input = host.querySelector<HTMLInputElement>('input[type=file]')!
  Object.defineProperty(input, 'files', { configurable: true, value: files.map(([name, text]) => new File([text], name)) })
  await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })); await new Promise(r => setTimeout(r, 50)) })
}
async function wish(text: string) {
  const field = [...host.querySelectorAll('label')].find(l => l.textContent!.includes('What should the model change?'))!.querySelector('textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, text)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

it('takes single places of a proposal and goes back to an earlier state', async () => {
  const text = 'a\nb\nc\nd\ne\nf\ng\nh\n'
  await choose(['x.txt', text])
  await wish('Capitals')
  model.mockResolvedValueOnce({ model: 'm', text: block('a', 'A') + '\n' + block('h', 'H') })
  await click('Propose changes')
  const ticks = host.querySelectorAll<HTMLInputElement>('.diff__place input')
  await act(async () => ticks[1].click())
  await click('Take the ticked changes')
  expect(editor()).toBe('A\nb\nc\nd\ne\nf\ng\nh\n')

  expect(host.querySelector('.states__list')!.textContent).toContain('Before: Capitals')
  await click('Look at the differences')
  expect(host.querySelector('.states__look .diff')).not.toBeNull()
  await click('Go back to this state')
  expect(editor()).toBe(text)
  // going back is a state of its own
  expect(host.querySelectorAll('.states__list > li')).toHaveLength(2)
})

it('lets the model revise its proposal with the comments', async () => {
  await choose(['x.txt', 'price\nrest\n'])
  await wish('Better name')
  model.mockResolvedValueOnce({ model: 'm', text: block('price', 'cost') })
  await click('Propose changes')
  await act(async () => [...host.querySelectorAll<HTMLElement>('tr[data-row]')].find(r => r.textContent!.includes('cost'))!.click())
  const field = host.querySelector<HTMLTextAreaElement>('.diff__comment textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, 'Call it total')
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await click('Save comment')
  model.mockResolvedValueOnce({ model: 'm', text: block('cost', 'total') })
  await click('Send comment')
  expect(JSON.stringify(model.mock.calls[1])).toContain('Call it total')
  expect(host.querySelector('.code-proposal')!.textContent).toContain('total')
  expect(host.querySelector('.diff__comment')).toBeNull()
  await click('Accept this file')
  expect(editor()).toBe('total\nrest\n')
})

it('closes a changed file at once and gives it back with its changes', async () => {
  await act(async () => root.render(<ToastProvider><CodeArea busy={false} blocked={null} perform={perform} progress={() => {}} /></ToastProvider>))
  await choose(['a.txt', 'one'])
  const field = host.querySelector<HTMLTextAreaElement>('.code-editor textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, 'one and more')
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => host.querySelector<HTMLElement>('[aria-label="Close a.txt"]')!.click())
  expect(host.querySelector('.code-editor')).toBeNull()
  await act(async () => [...document.querySelectorAll('button')].find(b => b.textContent === 'Undo')!.click())
  expect(editor()).toBe('one and more')
})

it('runs a page with the open files in it, and stops it on closing', async () => {
  await choose(['page.html', '<script src="app.js"></script>'], ['app.js', 'let a = 1'])
  expect(button('Run')).toBeDefined()
  await click('Preview')
  expect(host.querySelector('iframe')!.getAttribute('sandbox')).toBe('')
  await click('Run')
  expect(host.querySelector('iframe[src="/api/preview/page"]')).not.toBeNull()
  await click('Close')
  expect(host.querySelector('iframe')).toBeNull()
  expect(editor()).toContain('app.js')
})
