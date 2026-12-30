// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TEMPORARY_DRAFT, chatDraft, draftOf, forgetChatDrafts, moveDraft, quotedIn, setDraft, setQuoted, useDraft } from './drafts'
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
  setQuoted(chatDraft(null), ['c1', 'c2', 'c1'])
  expect(keys()).toEqual(['studio.text.chat.new', 'studio.text.from.chat.new'])
  forgetChatDrafts(() => false)
  expect(quotedIn(chatDraft(null))).toEqual(['c1', 'c2'])
  moveDraft(chatDraft(null), TEMPORARY_DRAFT)
  expect(quotedIn(TEMPORARY_DRAFT)).toEqual(['c1', 'c2'])
  expect(quotedIn(chatDraft(null))).toEqual([])
  expect(keys()).toEqual([])
  // the chat that was made for the message has them already
  moveDraft(TEMPORARY_DRAFT, chatDraft('c3'))
  expect(quotedIn(chatDraft('c3'))).toEqual([])
  expect(quotedIn(TEMPORARY_DRAFT)).toEqual([])
})

it('drops the messages of chats that are gone, nothing else', () => {
  for (const name of ['chat.new', 'chat.a', 'chat.gone', 'storyboard']) setDraft(name, name)
  forgetChatDrafts((id) => id === 'a')
  expect(keys()).toEqual(['studio.text.chat.a', 'studio.text.chat.new', 'studio.text.storyboard'])
})
