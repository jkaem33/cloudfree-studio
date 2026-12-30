// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { forgetQuestions, questionList, useInputHistory } from './inputHistory'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root
function Field({ chat, questions, temporary = false, start = '' }: { chat: string | null; questions: string[]; temporary?: boolean; start?: string }) {
  const [text, setText] = useState(start)
  const onKeyDown = useInputHistory({ home: `draft-${chat}`, chat, temporary, questions, text, setText })
  return <textarea value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKeyDown} />
}
const show = async (el: React.ReactNode) => act(async () => root.render(el))
const field = () => host.querySelector('textarea')!
async function press(key: string, at?: number) {
  const el = field()
  if (at !== undefined) el.setSelectionRange(at, at)
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
  await act(async () => {
    el.dispatchEvent(event)
    await new Promise((r) => requestAnimationFrame(() => r(null)))
  })
  return event.defaultPrevented
}

beforeEach(() => {
  forgetQuestions()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

it('goes back through the own messages and forward to the empty field again', async () => {
  await show(<Field chat="a" questions={['eins', 'zwei', 'drei']} />)
  await press('ArrowUp')
  expect(field().value).toBe('drei')
  await press('ArrowUp')
  expect(field().value).toBe('zwei')
  await press('ArrowUp')
  await press('ArrowUp') // the oldest one stays
  expect(field().value).toBe('eins')
  await press('ArrowDown')
  await press('ArrowDown')
  expect(field().value).toBe('drei')
  await press('ArrowDown')
  expect(field().value).toBe('')
  expect(await press('ArrowDown')).toBe(false)
})

it('never replaces what the person writes', async () => {
  await show(<Field chat="a" questions={['eins']} start="mein Entwurf" />)
  expect(await press('ArrowUp', 0)).toBe(false)
  expect(field().value).toBe('mein Entwurf')
})

it('takes a text that was brought back and changed for the own one', async () => {
  await show(<Field chat="a" questions={['eins', 'zwei']} />)
  await press('ArrowUp')
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field(), 'zwei, aber kürzer')
    field().dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(await press('ArrowUp', 0)).toBe(false)
  expect(field().value).toBe('zwei, aber kürzer')
})

it('moves only from the first and the last line', async () => {
  await show(<Field chat="a" questions={['eins', 'oben\nunten']} />)
  await press('ArrowUp')
  expect(field().value).toBe('oben\nunten')
  expect(await press('ArrowUp', 8)).toBe(false) // in the second line: the caret moves up
  await press('ArrowUp', 2)
  expect(field().value).toBe('eins')
})

it('puts this chat first, then others, and nothing from a temporary chat', async () => {
  await show(<Field key="t" chat="t" questions={['geheim']} temporary />)
  await show(<Field key="a" chat="a" questions={['aus a']} />)
  await show(<Field key="b" chat="b" questions={['doppelt', 'aus b', 'doppelt']} />)
  expect(questionList('b', ['doppelt', 'aus b', 'doppelt'])).toEqual(['doppelt', 'aus b', 'aus a'])
  await press('ArrowUp')
  await press('ArrowUp')
  await press('ArrowUp')
  expect(field().value).toBe('aus a')
  expect(JSON.stringify(localStorage)).not.toContain('aus a')
})
