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

it('footnotes speak the language of the person, and each answer keeps its own', async () => {
  setLang('de')
  await show('Eins[^1]\n\n[^1]: Text A', 'Zwei[^1]\n\n[^1]: Text B')
  expect([...host.querySelectorAll('h6')].map((h) => h.textContent)).toEqual(['Fußnoten', 'Fußnoten'])
  expect(host.querySelector('section a')!.getAttribute('aria-label')).toBe('Zurück zur Stelle mit Fußnote 1')
  const targets = [...host.querySelectorAll('sup a')].map((a) => document.getElementById(a.getAttribute('href')!.slice(1))!.textContent)
  expect(targets.map((text) => text!.trim().slice(0, 6))).toEqual(['Text A', 'Text B'])
  // a click stays in this window: to the note, and from there back
  Element.prototype.scrollIntoView = vi.fn()
  const number = host.querySelectorAll<HTMLElement>('sup a')[1]
  expect(number.getAttribute('target')).toBeNull()
  number.click()
  expect(document.activeElement).toBe(host.querySelectorAll('section a')[1])
  ;(document.activeElement as HTMLElement).click()
  expect(document.activeElement).toBe(number)
  setLang('en')
  await show('One[^1]\n\n[^1]: Text')
  expect(host.querySelector('h6')!.textContent).toBe('Footnotes')
})

it('a <br> in a table is a new line', async () => {
  await show('| a | b |\n|---|---|\n| eins<br>zwei | <i>x</i> |')
  expect(host.querySelector('td')!.innerHTML).toMatch(/^eins<br>\s*zwei$/)
  expect(host.querySelectorAll('td')[1].innerHTML).toBe('x')
})
