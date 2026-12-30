// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { StepList } from './StepList'
import { ToastProvider } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
let value: string

function Steps({ start }: { start?: string }) {
  const [text, setText] = useState(start)
  value = text ?? 'the example'
  return <StepList value={value} onChange={setText} example={text === undefined} disabled={false} />
}
const show = (start?: string) => act(async () => root.render(<ToastProvider><Steps key={start} start={start} /></ToastProvider>))
beforeEach(() => {
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => { act(() => root.unmount()); host.remove() })

const fields = () => [...host.querySelectorAll('textarea')]
const click = (text: string) => act(async () => [...document.querySelectorAll<HTMLElement>('button, [role=menuitem]')].find(b => b.textContent!.trim() === text)!.click())
const frame = () => act(async () => { await new Promise(done => requestAnimationFrame(done)) })
const type = (field: HTMLTextAreaElement, text: string) => act(async () => {
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, text)
  field.dispatchEvent(new Event('input', { bubbles: true }))
})
const press = (field: HTMLElement, key: string) => act(async () => { field.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })) })

it('makes a step of every pasted line and goes on with Enter and Backspace', async () => {
  await show('one')
  await type(fields()[0], 'one\ntwo\r\nthree')
  expect(value).toBe('one\ntwo\nthree')
  await frame()
  expect(document.activeElement).toBe(fields()[2])
  await press(fields()[2], 'Enter')
  await frame()
  expect(value).toBe('one\ntwo\nthree\n')
  expect(document.activeElement).toBe(fields()[3])
  // a second empty step helps nobody
  await press(fields()[3], 'Enter')
  expect(fields()).toHaveLength(4)
  await press(fields()[3], 'Backspace')
  expect(value).toBe('one\ntwo\nthree')
})

it('puts an idea in place of the example, joins it to own steps, and never takes it twice', async () => {
  await show()
  expect(value).toBe('the example')
  await click('Correct mistakes')
  const idea = value
  expect(idea).not.toContain('the example')
  await click('Correct mistakes')
  expect(value).toBe(idea)
  await frame()
  expect(document.activeElement).toBe(fields()[0])
  await click('Translate')
  expect(value.split('\n')).toHaveLength(2)
})

it('gives a removed step back', async () => {
  await show('one\ntwo')
  await act(async () => host.querySelectorAll<HTMLElement>('li .icon-btn')[1].click())
  await click('Remove')
  expect(value).toBe('one')
  await click('Undo')
  expect(value).toBe('one\ntwo')
})
