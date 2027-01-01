// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { ContinuedIn, LongChatNote, NoteSuggest } from './ChatExtras'
import { ChatMeter } from './ChatMeter'
import { MessageSources } from './Knowledge'
import { setLang } from '../i18n'
import type { ChatContextInfo, KnowledgePassage } from '../api/types'

/* Chat texts in both languages: English by default, German when chosen, and a switch re-renders. */

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setLang('en', { persist: false })
})

const ctx = (tokens: number): ChatContextInfo => ({ tokens, limit: 65536, warn_at: 49152 }) as ChatContextInfo
const NO_METER = { last: null, total_seconds: 0, answers: 0 }
const meterText = () => host.querySelector('[role="meter"]')?.getAttribute('aria-valuetext') ?? ''
const passage = (n: number): KnowledgePassage =>
  ({ n, name: 'lease.pdf', rel: 'docs/lease.pdf', pfad: '/Users/x/docs/lease.pdf', text: 'Deposit: three months.' }) as KnowledgePassage

describe('chat texts', () => {
  it('say below the passages what the search could not look at yet', () => {
    act(() => root.render(<MessageSources passages={[passage(1)]} hint="One file was not read yet." onOpen={() => {}} />))
    expect(host.textContent).toBe('1 source from your foldersOne file was not read yet.')
    act(() => root.render(<MessageSources passages={[]} hint="One file was not read yet." onOpen={() => {}} />))
    expect(host.textContent).toBe('One file was not read yet.')
  })

  it('render in English by default', () => {
    act(() =>
      root.render(
        <>
          <ChatMeter ctx={ctx(50000)} meter={NO_METER} />
          <LongChatNote ctx={ctx(50000)} onSummarize={() => {}} disabled={false} />
          <ContinuedIn title="" onOpen={() => {}} />
          <MessageSources passages={[passage(1), passage(2)]} onOpen={() => {}} />
        </>,
      ),
    )
    const text = host.textContent ?? ''
    expect(meterText()).toBe('Room in the chat: 76% full, about 100 of 131 pages of text. Nearly full.')
    expect(text).toContain('76% full')
    expect(text).toContain('The chat is long: about 100 of 131 pages of text.')
    expect(text).toContain('Go on in a new chat')
    expect(text).toContain('Continued in “Continuation”')
    expect(text).toContain('2 sources from your folders')
  })

  it('render in German and follow a language switch', () => {
    setLang('de', { persist: false })
    act(() =>
      root.render(
        <>
          <ChatMeter ctx={ctx(50000)} meter={NO_METER} />
          <NoteSuggest initial="Ich fahre Rad" onSave={async () => {}} onDismiss={() => {}} />
          <MessageSources passages={[passage(1)]} onOpen={() => {}} />
        </>,
      ),
    )
    let text = host.textContent ?? ''
    expect(meterText()).toBe('Platz im Chat: 76\u00a0% voll, etwa 100 von 131 Seiten Text. Fast voll.')
    expect(text).toContain('76\u00a0% voll')
    expect(text).toContain('Als Notiz merken?')
    expect(text).toContain('1 Fundstelle aus deinen Ordnern')
    // what the person wrote is never translated
    expect((host.querySelector('.note-suggest textarea') as HTMLTextAreaElement).value).toBe('Ich fahre Rad')

    act(() => setLang('en', { persist: false }))
    text = host.textContent ?? ''
    expect(text).toContain('Remember as a note?')
    expect(text).toContain('1 source from your folders')
    expect(host.querySelector('.note-suggest textarea')?.getAttribute('aria-label')).toBe('Note text')
  })
})
