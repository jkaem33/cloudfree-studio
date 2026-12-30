// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TEMPORARY_DRAFT, addQuoted, chatDraft, draftOf, forgetChatDrafts, moveDraft, quotedIn, setDraft, useDraft } from './drafts'
import { mirrored } from './persist'
import { anyUnsaved } from './unsaved'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
let host: HTMLElement
let root: Root
let write: (next: string | ((now: string) => string)) => void

function Field({ name }: { name: string }) {
  const [text, setText] = useDraft(name)
  write = setText
  return <p>{text}</p>
}
const show = (name: string) => act(() => root.render(<Field name={name} />))
const shown = () => host.querySelector('p')!.textContent
const keys = () => Object.keys(localStorage).sort()

beforeEach(() => {
  localStorage.clear()
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.restoreAllMocks()
})

it('keeps a text with the Studio data until it is empty', () => {
  show('chat.new')
  act(() => write('half a sent'))
  act(() => write((now) => now + 'ence'))
  expect(shown()).toBe('half a sentence')
  expect(localStorage.getItem('studio.text.chat.new')).toBe('half a sentence')
  expect(mirrored('studio.text.chat.new')).toBe(true)
  // a new page
  act(() => root.unmount())
  root = createRoot(host)
  show('chat.new')
  expect(shown()).toBe('half a sentence')
  act(() => write(''))
  expect(keys()).toEqual([])
})

it('writes where the text was started, also when the field shows another one by now', () => {
  show('chat.a')
  const spoken = write
  show('chat.b')
  act(() => write('for b'))
  act(() => spoken('for a'))
  expect(shown()).toBe('for b')
  show('chat.a')
  expect(shown()).toBe('for a')
})

it('counts a text as unsaved when it does not fit, and keeps it on the page', () => {
  show('work.input')
  act(() => write('x'.repeat(250_001)))
  expect([shown()!.length, keys(), anyUnsaved()]).toEqual([250_001, [], true])
  act(() => write('short'))
  expect(anyUnsaved()).toBe(false)
  const full = vi.spyOn(Object.getPrototypeOf(localStorage), 'setItem').mockImplementation(() => { throw new DOMException('full', 'QuotaExceededError') })
  act(() => write('no room'))
  expect([shown(), anyUnsaved()]).toEqual(['no room', true])
  full.mockRestore()
  act(() => write(''))
  expect(anyUnsaved()).toBe(false)
})

it('moves a message to the chat that goes on with it, before what is there', () => {
  setDraft(chatDraft(null), 'one')
  setDraft(chatDraft('a'), 'two')
  moveDraft(chatDraft(null), chatDraft('a'))
  expect([draftOf(chatDraft(null)), draftOf(chatDraft('a'))]).toEqual(['', 'one\ntwo'])
})

it('takes the chats a message quotes along, and writes none for a temporary chat', () => {
  setDraft(chatDraft(null), '> a')
  addQuoted(chatDraft(null), ['c1', 'c2', 'c1'])
  expect(keys()).toEqual(['studio.text.chat.new', 'studio.text.from.chat.new'])
  forgetChatDrafts(() => false)
  expect(quotedIn(chatDraft(null))).toEqual(['c1', 'c2'])
  moveDraft(chatDraft(null), TEMPORARY_DRAFT)
  expect(quotedIn(TEMPORARY_DRAFT)).toEqual(['c1', 'c2'])
  // only a message that went out ends them: the quote may still come back here
  expect(quotedIn(chatDraft(null))).toEqual(['c1', 'c2'])
  expect(keys()).toEqual(['studio.text.from.chat.new'])
  // the chat that was made for the message has them already
  moveDraft(TEMPORARY_DRAFT, chatDraft('c3'))
  expect(quotedIn(chatDraft('c3'))).toEqual([])
  expect(quotedIn(TEMPORARY_DRAFT)).toEqual([])
})

it('a second window takes away only the quotes of its own text', async () => {
  const name = chatDraft(null)
  show(name)  // this window is the second one: its new chat is open and empty
  vi.resetModules()
  const first = await import('./drafts')
  const { createElement } = await import('react')
  const other = (await import('react-dom/client')).createRoot(document.createElement('div'))
  const Other = () => createElement('p', null, first.useDraft(name)[0])
  const reactAct = (await import('react')).act
  reactAct(() => other.render(createElement(Other)))
  const store = () => [localStorage.getItem('studio.text.chat.new'), localStorage.getItem('studio.text.from.chat.new')]
  reactAct(() => { first.addQuoted(name, ['c1']); first.setDraft(name, '> a') })
  expect([store(), quotedIn(name)]).toEqual([['> a', 'c1'], []])
  // the second one sends a message of its own
  act(() => write('hi'))
  expect(store()).toEqual(['hi', null])
  act(() => { write(''); moveDraft(name, chatDraft('b')) })
  expect(first.quotedIn(name)).toEqual(['c1'])
  reactAct(() => first.setDraft(name, '> a!'))
  expect(store()).toEqual(['> a!', 'c1'])
  // it has the quote too by now, and is done with it
  act(() => { addQuoted(name, ['c1']); moveDraft(name, chatDraft('b')) })
  expect([quotedIn(name), store()]).toEqual([[], ['> a!', 'c1']])
  reactAct(() => { first.setDraft(name, ''); first.moveDraft(name, chatDraft('d')) })
  expect([first.quotedIn(name), store()]).toEqual([[], [null, null]])
  reactAct(() => other.unmount())
})

it('a message that does not fit into the store leaves the quotes of another window alone', () => {
  const name = chatDraft(null)
  show(name)
  act(() => { addQuoted(name, ['c1']); write('> a') })
  // another window writes its own message
  localStorage.setItem('studio.text.chat.new', '> b')
  localStorage.setItem('studio.text.from.chat.new', 'c1 c2')
  const store = () => [localStorage.getItem('studio.text.chat.new'), localStorage.getItem('studio.text.from.chat.new')]
  act(() => write('> a' + 'x'.repeat(250_001)))
  act(() => addQuoted(name, ['c3']))
  expect([store(), quotedIn(name), anyUnsaved()]).toEqual([['> b', 'c1 c2'], ['c1', 'c3'], true])
  act(() => write('> a!'))
  expect([store(), anyUnsaved()]).toEqual([['> a!', 'c1 c3'], false])
})

it('stores no text without the quotes in it', () => {
  const name = chatDraft(null)
  show(name)
  act(() => { addQuoted(name, ['c1']); write('> a') })
  const real = Storage.prototype.setItem
  const full = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key: string, value: string) {
    if (key.includes('.from.')) throw new DOMException('full', 'QuotaExceededError')
    real.call(this, key, value)
  })
  act(() => write('> a b'))
  expect([shown(), quotedIn(name), localStorage.getItem('studio.text.chat.new'), anyUnsaved()]).toEqual(['> a b', ['c1'], null, true])
  // another chat and back
  show(chatDraft('x'))
  show(name)
  expect([shown(), quotedIn(name)]).toEqual(['> a b', ['c1']])
  full.mockRestore()
  act(() => write('> a b c'))
  expect([localStorage.getItem('studio.text.from.chat.new'), anyUnsaved()]).toEqual(['c1', false])
})

it('drops the messages of chats that are gone, nothing else', () => {
  for (const name of ['chat.new', 'chat.a', 'chat.gone', 'storyboard']) setDraft(name, name)
  forgetChatDrafts((id) => id === 'a')
  expect(keys()).toEqual(['studio.text.chat.a', 'studio.text.chat.new', 'studio.text.storyboard'])
})
