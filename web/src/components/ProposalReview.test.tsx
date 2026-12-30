// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ProposalReview } from './ProposalReview'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const before = ['one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine'].join('\n')
const after = before.replace('two', 'TWO').replace('nine', 'NINE')
let host: HTMLElement
let root: Root
const accept = vi.fn(), reject = vi.fn(), send = vi.fn()

beforeEach(() => {
  vi.clearAllMocks()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  act(() => root.render(<ProposalReview before={before} after={after} label="file" busy={false} onAccept={accept} onReject={reject} onSend={send} />))
})
afterEach(() => { act(() => root.unmount()); host.remove() })

const button = (text: string) => [...host.querySelectorAll('button')].find(b => b.textContent === text)!
const row = (text: string) => [...host.querySelectorAll<HTMLElement>('tr[data-row]')].find(r => r.textContent!.includes(text))!
const press = (target: HTMLElement, key: string, more = {}) => act(() => { target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, ...more })) })
function type(field: HTMLTextAreaElement, text: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, text)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

it('accepts everything, or only the ticked places', () => {
  act(() => button('Accept this file').click())
  expect(accept).toHaveBeenLastCalledWith([])
  const ticks = [...host.querySelectorAll<HTMLInputElement>('.diff__place input')]
  expect(ticks).toHaveLength(2)
  act(() => ticks[1].click())
  expect(row('NINE').className).toContain('diff__left')
  act(() => button('Take the ticked changes').click())
  expect(accept).toHaveBeenLastCalledWith([[8, 9, 8, 9]])
  // nothing ticked: there is nothing to accept, only to reject
  act(() => ticks[0].click())
  expect(button('Take the ticked changes').disabled).toBe(true)
  act(() => button('Reject this file').click())
  expect(reject).toHaveBeenCalledOnce()
})

it('takes comments with the keyboard alone and sends them', () => {
  const first = host.querySelector<HTMLElement>('tr[data-row][tabindex="0"]')!
  press(first, 'ArrowDown')
  press(row('TWO'), 'Enter')
  const field = host.querySelector('textarea')!
  expect(field.getAttribute('aria-label')).toContain('2')
  type(field, 'In lower case, please.')
  press(field, 'Enter', { ctrlKey: true })
  expect(host.querySelector('.diff__comment')!.textContent).toContain('In lower case, please.')
  act(() => button('Send comment').click())
  expect(send).toHaveBeenCalledWith([{ side: 'new', line: 2, quote: 'TWO', text: 'In lower case, please.' }], [])
  // removed again: nothing to send
  act(() => button('Remove').click())
  expect(button('Send comment')).toBeUndefined()
})

it('leaves the field with Escape and keeps the window open', () => {
  act(() => row('NINE').click())
  const outside = vi.fn()
  document.body.addEventListener('keydown', outside, { once: true })
  type(host.querySelector('textarea')!, 'half')
  press(host.querySelector('textarea')!, 'Escape')
  expect(host.querySelector('textarea')).toBeNull()
  expect(outside).not.toHaveBeenCalled()
})
