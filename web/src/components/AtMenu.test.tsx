// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, useRef, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { SourceChat, SourceFile, SourceHits } from '../api/sources'
import { atQuery, useAtMenu } from './AtMenu'
import { SETTINGS_EVENT } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const FILE = (name: string, more: Partial<SourceFile> = {}): SourceFile => ({ folder: 'f1', path: `Rent/${name}`, name, rel: `Contracts/Rent/${name}`, size: 10, cloud: false, ...more })
const CHAT = (id: string, title: string): SourceChat => ({ id, title, updated_at: '2026-12-20T08:00:00Z' })
const HITS = (more: Partial<SourceHits> = {}): SourceHits => ({ files: [], chats: [], folders: true, more: { files: 0, chats: 0 }, reading: false, available: true, ...more })

let host: HTMLDivElement
let root: Root
let asked: string[]
let answer: (query: string) => SourceHits
const onFile = vi.fn()
const onChat = vi.fn()

function Field({ chosen }: { chosen: string[] }) {
  const [text, setText] = useState('')
  const input = useRef<HTMLTextAreaElement>(null)
  const at = useAtMenu({ text, setText, input, chatId: 'c1', chosen, onFile, onChat })
  return (
    <>
      {at.menu}
      <textarea ref={input} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={at.onKeyDown} {...at.field} />
      <button onClick={() => at.insert()}>insert</button>
    </>
  )
}

const settle = (ms = 180) => act(async () => { await new Promise((r) => setTimeout(r, ms)) })
const field = () => host.querySelector('textarea')!
/** `|` is the cursor. */
async function type(value: string) {
  const caret = value.includes('|') ? value.indexOf('|') : value.length
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field(), value.replaceAll('|', ''))
    field().setSelectionRange(caret, caret)
    field().dispatchEvent(new Event('input', { bubbles: true }))
  })
  await settle()
}
const press = (key: string) => {
  const e = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
  act(() => { field().dispatchEvent(e) })
  return e.defaultPrevented
}
const options = () => [...host.querySelectorAll('[role=option]')].map((o) => o.querySelector('.at__name')!.textContent)
const chosen = () => host.querySelector('[aria-selected=true] .at__name')?.textContent
const show = (ids: string[] = []) => act(() => root.render(<Field chosen={ids} />))

beforeEach(() => {
  asked = []
  answer = () => HITS()
  onFile.mockReset()
  onChat.mockReset()
  Element.prototype.scrollIntoView = () => {}
  vi.stubGlobal('fetch', async (input: string) => {
    const query = new URL(input, 'http://x').searchParams.get('q') ?? ''
    asked.push(query)
    return new Response(JSON.stringify(answer(query)), { headers: { 'content-type': 'application/json' } })
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('knows an @ that starts a word, and leaves addresses alone', () => {
  expect(atQuery('@', 1)).toEqual({ start: 0, query: '' })
  expect(atQuery('Look at @lease 2023', 19)).toEqual({ start: 8, query: 'lease 2023' })
  expect(atQuery('(@lea', 5)).toEqual({ start: 1, query: 'lea' })
  // the cursor counts, not the end of the text
  expect(atQuery('@lease and more', 3)).toEqual({ start: 0, query: 'le' })
  expect(atQuery('anna@example.org', 16)).toBeNull()
  expect(atQuery('@ lease', 7)).toBeNull()
  expect(atQuery('@lease\nnext line', 16)).toBeNull()
})

describe('the @ list', () => {
  beforeEach(() => { answer = () => HITS({ files: [FILE('lease.pdf'), FILE('far.pdf', { cloud: true })], chats: [CHAT('k1', 'Lease and deposit')] }) })

  it('shows files and chats in groups and takes one with the keyboard', async () => {
    show()
    await type('What does @lea| say?')
    expect(asked).toEqual(['lea'])
    expect([...host.querySelectorAll('[role=group]')].map((g) => document.getElementById(g.getAttribute('aria-labelledby')!)!.textContent)).toEqual(['Files', 'Chats'])
    expect(options()).toEqual(['lease.pdf', 'far.pdf', 'Lease and deposit'])
    expect(field().getAttribute('aria-activedescendant')).toBe(host.querySelector('[aria-selected=true]')!.id)
    expect(host.querySelector('[role=status]')!.textContent).toContain('3 hits')
    expect(press('ArrowUp')).toBe(true)
    expect(chosen()).toBe('Lease and deposit')
    press('ArrowDown')
    expect(chosen()).toBe('lease.pdf')
    expect(press('Enter')).toBe(true)
    expect(onFile).toHaveBeenCalledWith(expect.objectContaining({ folder: 'f1', path: 'Rent/lease.pdf' }))
    // the name takes the place of what was typed, so that the question can be read
    expect(field().value).toBe('What does lease.pdf say?')
    expect(options()).toEqual([])
  })

  it('leaves nothing behind when the @ was all there was, and names a chat in quotes elsewhere', async () => {
    show()
    await type('@lea')
    press('Tab')
    expect(field().value).toBe('')
    await settle(40)
    await type('As in @lea')
    press('ArrowUp')
    press('Enter')
    expect(onChat).toHaveBeenCalledWith(expect.objectContaining({ id: 'k1' }))
    expect(field().value).toBe('As in “Lease and deposit” ')
  })

  it('does not take a file that is only in iCloud', async () => {
    show()
    await type('@far')
    press('ArrowDown')
    expect(host.querySelector('[aria-selected=true]')!.getAttribute('aria-disabled')).toBe('true')
    expect(press('Enter')).toBe(true)
    expect(onFile).not.toHaveBeenCalled()
    expect(host.textContent).toContain('only in the cloud')
  })

  it('does not offer a chat twice, and Escape goes on as text until the next @', async () => {
    show(['k1'])
    await type('@lea')
    expect(options()).toEqual(['lease.pdf', 'far.pdf'])
    expect(press('Escape')).toBe(true)
    expect(options()).toEqual([])
    expect(press('Enter')).toBe(false)
    await type('@lease')
    expect(options()).toEqual([])
    await type('nothing')
    await type('nothing @l')
    expect(options()).toHaveLength(2)
  })

  it('keeps the chats in sight below many files', async () => {
    answer = () => HITS({ files: Array.from({ length: 8 }, (_, i) => FILE(`f${i}.pdf`)), chats: [CHAT('k1', 'One')], more: { files: 5, chats: 0 } })
    show()
    await type('@')
    expect(options()).toEqual(['f0.pdf', 'f1.pdf', 'f2.pdf', 'f3.pdf', 'One'])
    expect(host.textContent).toContain('9 more, type more letters')
  })

  it('opens from the + menu where the cursor stands', async () => {
    show()
    await type('Read this|')
    act(() => host.querySelector('button')!.click())
    await settle()
    expect(field().value).toBe('Read this @')
    expect(options()).toHaveLength(3)
  })
})

describe('without a hit', () => {
  it('says so for one word, and gets out of the way in a sentence', async () => {
    show()
    await type('@xyz')
    expect(host.querySelector('.at__note')!.textContent).toBe('No file and no chat with that name.')
    // Enter still sends
    expect(press('Enter')).toBe(false)
    await type('@xyz is a word')
    expect(host.querySelector('.at')).toBeNull()
    // nothing starts with "xyz", so the longer text does not ask again
    expect(asked).toEqual(['xyz'])
  })

  it('offers to share a folder when there is none', async () => {
    answer = () => HITS({ folders: false })
    const settings = vi.fn()
    window.addEventListener(SETTINGS_EVENT, settings)
    show()
    await type('@')
    act(() => host.querySelector<HTMLButtonElement>('.at .link-btn')!.click())
    expect(settings).toHaveBeenCalledOnce()
    window.removeEventListener(SETTINGS_EVENT, settings)
  })

  it('asks again while Studio still walks through the folders', async () => {
    answer = () => (asked.length < 2 ? HITS({ reading: true }) : HITS({ files: [FILE('late.pdf')] }))
    show()
    await type('@')
    expect(host.textContent).toContain('Still looking through your folders')
    await settle(1000)
    expect(options()).toEqual(['late.pdf'])
  })
})
