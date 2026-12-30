// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLang } from '../i18n'
import { Markdown } from './Markdown'

vi.mock('react-markdown', async (original) => {
  const real = await original<typeof import('react-markdown')>()
  return { ...real, default: (props: { children: string }) => {
    if (props.children.includes('breaks the parser')) throw new RangeError('Maximum call stack size exceeded')
    return <real.default {...props} />
  } }
})
vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(async () => {
  setLang('en')
  await act(async () => root.unmount())
  host.remove()
})
const show = (...texts: string[]) => act(async () => root.render(<>{texts.map((text, i) => <Markdown key={i} text={text} />)}</>))
const messages = () => [...host.children].map((el) => el.textContent)

it.each([['en', 'cannot be shown with formatting'], ['de', 'nicht mit Formatierung zeigen']] as const)('a text the parser fails on takes only its own place (%s)', async (lang, note) => {
  setLang(lang)
  await show('**one**', 'this *breaks the parser*\nhere', '**three**')
  expect(messages()[0]).toBe('one')
  expect(messages()[2]).toBe('three')
  expect(messages()[1]).toContain(note)
  expect(messages()[1]).toContain('this *breaks the parser*\nhere')
  await show('**one**', 'this **works**', '**three**')
  expect(messages()).toEqual(['one', 'this works', 'three'])
})

it('extreme nesting shows as it was written, and the message beside it as usual', async () => {
  const deep = '>'.repeat(20_000) + ' bottom'
  await show(deep, '**two**')
  expect(messages()[0]).toContain(deep)
  expect(host.querySelector('blockquote')).toBeNull()
  expect(host.querySelector('strong')!.textContent).toBe('two')
})
