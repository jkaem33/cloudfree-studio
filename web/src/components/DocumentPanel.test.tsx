// @vitest-environment jsdom
import { act, useRef } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatDocument, Sheets } from '../api/types'
import { setLang } from '../i18n'
import type { KnowledgePassage } from '../api/types'
import { passageLines } from '../lib/passageMark'
import { DocumentPanel, type PanelView } from './DocumentPanel'
import { setCopyOff } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

vi.mock('./PdfPages', async () => {
  const { useEffect } = await import('react')
  return {
    default: function FakePages({ bytes, zoom, onPage, onPages, onZoom, onError, onLost, jump, selectable }: import('./DocumentPanel').PagesProps & { onLost: () => void }) {
      useEffect(() => {
        if (bytes.byteLength < 5) return onError(new Error('Invalid PDF structure'))
        onPages(12)
        if (new TextDecoder().decode(bytes) === 'huge picture') onLost()
      }, [bytes]) // eslint-disable-line react-hooks/exhaustive-deps
      useEffect(() => onZoom(zoom ?? 1), [zoom, onZoom])
      useEffect(() => { if (jump.page) onPage(jump.page) }, [jump, onPage])
      return <div className="fake-pdf" data-page={jump.page ?? ''} data-marked={jump.marked} data-selectable={selectable} />
    },
  }
})

const DOC = (more: Partial<ChatDocument> = {}): ChatDocument =>
  ({ id: 'd1', name: 'Handbook.pdf', kind: 'pdf', size: 9, page_count: 2, pages_total: 12, tokens: 50, truncated: false, original: true, ...more }) as ChatDocument

let host: HTMLDivElement
let root: Root
let paths: string[]
let replies: Record<string, () => Response>
let width: number
let resized: (() => void)[]
let close: ReturnType<typeof vi.fn<() => void>>

function Page({ view, chatId = 'c1' }: { view: PanelView | null; chatId?: string | null }) {
  const pane = useRef<HTMLElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  return (
    <main ref={pane}>
      {/* as in document-panel.css: a <dialog> that is not open shows too */}
      <style>{'.dp { display: flex }'}</style>
      <button id="opener">open</button>
      <textarea ref={input} />
      <DocumentPanel view={view} chatId={chatId} pane={pane} focusAfter={input} onChoose={() => {}} onClose={close} />
    </main>
  )
}
let seq = 0
const show = (doc: ChatDocument, more: { page?: number; choices?: ChatDocument[] } = {}): PanelView =>
  ({ type: 'document', doc, page: more.page ?? null, choices: more.choices, seq: ++seq, opener: document.getElementById('opener') })
const settle = () => act(async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 5)) })
async function render(view: PanelView | null, chatId?: string | null) {
  act(() => root.render(<Page view={view} chatId={chatId} />))
  await settle()
}
const panel = () => host.querySelector<HTMLElement>('.dp')
const button = (name: string) => [...host.querySelectorAll<HTMLElement>('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent) === name)
const pick = async (label: string) => {
  act(() => [...host.querySelectorAll<HTMLElement>('.dp-bar .seg__opt')].find((o) => o.textContent === label)!.click())
  await settle()
}
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'content-type': 'application/json' } })

beforeEach(() => {
  localStorage.clear()
  setLang('en')
  width = 1200
  resized = []
  paths = []
  close = vi.fn()
  replies = {
    '/api/chats/c1/dokumente/d1': () => json({ ...DOC(), pages: [{ n: 1, text: 'First page' }, { n: 2, text: 'Second page' }] }),
    '/api/chats/c1/dokumente/d1/original': () => new Response('a whole file'),
  }
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockImplementation(() => width)
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open') }
  vi.stubGlobal('ResizeObserver', class {
    constructor(tell: () => void) { resized.push(tell) }
    observe() {}
    disconnect() {}
  })
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('fetch', async (path: string) => {
    paths.push(path)
    return replies[path]?.() ?? json({ detail: 'Not found.' }, 404)
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  act(() => root.render(<Page view={null} />))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setCopyOff(false)
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('the panel', () => {
  it('stands beside the chat, takes the focus and gives it back', async () => {
    host.querySelector<HTMLElement>('#opener')!.focus()
    await render(show(DOC()))
    // not an open dialog: the shortcuts and the dictation of the chat go on beside it
    expect(document.querySelector('dialog[open]')).toBeNull()
    expect(document.activeElement).toBe(panel())
    expect(host.querySelector('main')!.style.getPropertyValue('--doc-w')).toBe('600px')
    expect(host.querySelector('.dp-meta')!.textContent).toBe('PDF · 12 pages')
    act(() => void panel()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })))
    expect(close).toHaveBeenCalledTimes(1)
    await render(null)
    expect(document.activeElement!.id).toBe('opener')
    await act(() => new Promise((r) => setTimeout(r, 260)))
    expect(panel()).toBeNull()
    expect(host.querySelector('main')!.hasAttribute('data-doc')).toBe(false)
  })

  it('changes its width with the keyboard and remembers it', async () => {
    await render(show(DOC()))
    const edge = host.querySelector<HTMLElement>('[role=separator]')!
    const press = (key: string) => act(() => void edge.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true })))
    press('ArrowLeft')
    expect(edge.getAttribute('aria-valuenow')).toBe('624')
    press('End')
    expect(edge.getAttribute('aria-valuenow')).toBe(edge.getAttribute('aria-valuemax'))
    press('Home')
    expect(panel()!.style.width).toBe('360px')
    expect(localStorage.getItem('studio.documentWidth')).toBe('360')
  })

  it('is a dialog over everything where there is no room for both', async () => {
    width = 700
    await render(show(DOC()))
    expect(panel()!.hasAttribute('open')).toBe(true)
    expect(host.querySelector('[role=separator]')).toBeNull()
    expect(host.querySelector('main')!.hasAttribute('data-doc')).toBe(false)
  })

  it('keeps the document, its page, zoom and focus when the room changes', async () => {
    await render(show(DOC(), { page: 3 }))
    const [before, pages] = [panel(), host.querySelector('.fake-pdf')]
    act(() => button('Zoom in')!.click())
    act(() => button('Zoom in')!.focus())
    for (const [next, open] of [[800, true], [1200, false]] as const) {
      width = next
      act(() => resized.forEach((tell) => tell()))
      expect(panel()).toBe(before)
      expect(panel()!.hasAttribute('open')).toBe(open)
      expect(host.querySelector('.fake-pdf')).toBe(pages)
      expect(host.querySelector<HTMLInputElement>('.dp-nav__page')!.value).toBe('3')
      expect(host.querySelector('.dp-zoom__value')!.textContent).toBe('125%')
      expect(document.activeElement).toBe(button('Zoom in'))
    }
    // what is typed beside the panel keeps the focus, until the panel covers it
    const input = host.querySelector<HTMLElement>('textarea')!
    act(() => input.focus())
    width = 1100
    act(() => resized.forEach((tell) => tell()))
    expect(document.activeElement).toBe(input)
    width = 800
    act(() => resized.forEach((tell) => tell()))
    expect(document.activeElement).toBe(panel())
  })

  it('keeps the focus on a button that has come to its end', async () => {
    await render(show(DOC(), { page: 11 }))
    for (const [name, times] of [['Zoom in', 9], ['Next page', 3]] as const) {
      act(() => button(name)!.focus())
      expect(button(name)!.hasAttribute('aria-disabled')).toBe(false)
      for (let i = 0; i < times; i++) act(() => button(name)!.click())
      expect(button(name)!.getAttribute('aria-disabled')).toBe('true')
      expect(document.activeElement).toBe(button(name))
    }
    expect(host.querySelector('.dp-zoom__value')!.textContent).toBe('300%')
    expect(host.querySelector<HTMLInputElement>('.dp-nav__page')!.value).toBe('12')
  })
})

describe('what it shows', () => {
  it('goes to the page an answer named, and to the text the model got', async () => {
    await render(show(DOC(), { page: 2 }))
    const pages = host.querySelector<HTMLElement>('.fake-pdf')!
    expect([pages.dataset.page, pages.dataset.marked, pages.dataset.selectable]).toEqual(['2', 'true', 'true'])
    await pick('Text for the model')
    expect(host.querySelector('.dp-text')!.textContent).toContain('Second page')
    expect(host.querySelector('.dp-foot')!.textContent).toBe('This is the text the chat model gets from the file.')
  })

  it('has only the text of an older document, and says why, in both languages', async () => {
    await render(show(DOC({ original: false, truncated: true })))
    expect(host.querySelector('.dp-note')!.textContent).toContain('kept only the text of this document')
    expect(host.querySelector('.dp-note--cut')!.textContent).toContain('only pages 1–2 of 12')
    expect(host.querySelector('.dp-text')!.textContent).toContain('First page')
    expect(button('Download the document')).toBeUndefined()
    expect(paths).toEqual(['/api/chats/c1/dokumente/d1'])
    act(() => setLang('de'))
    expect(host.querySelector('.dp-note')!.textContent).toContain('nur den Text behalten')
    expect(button('Schließen')).toBeDefined()
  })

  it('says of a long document what the model has read of it so far, and before sending what is searched', async () => {
    const LONG = DOC({ truncated: true, by_question: true, pages_total: 120, original: false })
    replies['/api/chats/c1/dokumente/d1'] = () => json({ ...LONG, read: [1, 118], pages: [{ n: 1, text: 'First page' }, { n: 118, text: 'The warranty' }] })
    await render(show(LONG, { page: 118 }))
    const notes = () => [...host.querySelectorAll('.dp-note')].map((n) => n.textContent).join(' ')
    expect(host.querySelector('.dp-text')!.textContent).toContain('The warranty')
    expect(notes()).toContain('what the chat model has read so far')
    expect(host.querySelector('.dp-note--cut')).toBeNull()
    await render(show(LONG, { page: 80 }))
    expect(notes()).toContain('The chat model has not read page 80 yet')
    replies['/api/dokumente/d1'] = () => json({ ...LONG, pages: [{ n: 80, text: 'Everything' }] })
    await render(show(LONG), null)
    expect(notes()).toContain('picks the parts that fit')
    expect(host.querySelector('.dp-foot')!.textContent).toContain('looks for the parts that fit')
  })

  it.each([['doc', 'Letter.doc', 'Word'], ['odt', 'Letter.odt', 'LibreOffice'], ['rtf', 'Letter.rtf', 'RTF']] as const)(
    'lays out the text of a .%s file, says where its look is, and can save it', async (kind, name, label) => {
      const text = '# Lease\n\n- Cellar\n\n| Rent | 840 |\n| Heat | 90 |\n\nSigned *here*'
      replies['/api/chats/c1/dokumente/d1/text'] = () => json({ kind, truncated: false, pages: [{ n: 1, text }] })
      await render(show(DOC({ kind, name, page_count: null, pages_total: null })))
      expect(paths).toEqual(['/api/chats/c1/dokumente/d1/text'])
      expect(host.querySelector('.dp-meta')!.textContent).toBe(label)
      expect(host.querySelector('.dp-note')!.textContent).toContain(`${kind === 'odt' ? '' : 'Word or '}LibreOffice shows its pictures and exact look.`)
      expect(host.querySelector('.dp-laid')!.innerHTML.replace(/ (class|style)="[^"]*"/g, '')).toBe(
        '<h3>Lease</h3><ul><li>Cellar</li></ul><div><table><tbody><tr><td>Rent</td><td>840</td></tr><tr><td>Heat</td><td>90</td></tr></tbody></table></div><p>Signed *here*</p>')
      expect(button('Download the document')).toBeDefined()
      await pick('Text for the model')
      expect(host.querySelector('.dp-text')!.textContent).toContain('First page')
    })

  it('names a table and a presentation of LibreOffice as what they are', async () => {
    replies['/api/chats/c1/dokumente/d1/tabellen'] = () => json(SHEETS)
    await render(show(DOC({ kind: 'xlsx', name: 'Costs.ODS', page_count: null, pages_total: null })))
    expect(host.querySelector('.dp-meta')!.textContent).toBe('LibreOffice')
    expect(host.querySelector('.sheets, .sheet')).not.toBeNull()
  })

  it('says of a Word file too large to show that this is the reason', async () => {
    await render(show(DOC({ kind: 'docx', original: false, text_only: true })))
    expect(host.querySelector('.dp-note')!.textContent).toContain('This Word file is too large to show')
  })

  it('says that a broken PDF cannot be shown, with its text below', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    replies['/api/chats/c1/dokumente/d1/original'] = () => new Response('bad')
    await render(show(DOC()))
    expect(host.querySelector('[role=alert]')!.textContent).toContain('This document cannot be shown as it looks. Below is its text.')
    expect(host.querySelector('.dp-text')!.textContent).toContain('First page')
  })

  it.each([[404, 'The original file is gone.'], [409, 'Not now.'], [413, 'This file is too large to show.']])('shows the text and why where the server has no original (%i)', async (status, detail) => {
    replies['/api/chats/c1/dokumente/d1/original'] = () => json({ detail }, status)
    await render(show(DOC()))
    expect(host.querySelector('.dp-note')!.textContent).toBe(`${detail} Below is its text.`)
    expect(host.querySelector('.dp-text')!.textContent).toContain('First page')
    expect(host.querySelector('[role=alert]')).toBeNull()
    expect(!!button('Download the document')).toBe(status !== 404)
  })

  it('names the reason of an attached document that is too large to show', async () => {
    replies = { '/api/dokumente/d1/original': () => json({ detail: 'Too large to show.' }, 413) }
    await render(show(DOC()), 'c1')
    expect(host.querySelector('.dp-note')!.textContent).toContain('Too large to show.')
  })

  it('says that a picture in a PDF is too large, and keeps the focus when it asks again', async () => {
    replies['/api/chats/c1/dokumente/d1/original'] = () => new Response('huge picture')
    await render(show(DOC()))
    expect(host.querySelector('.dp-note')!.textContent).toBe('Some pictures are too large to show. They are missing here.')
    replies['/api/chats/c1/dokumente/d2/original'] = () => json({ detail: 'Broken.' }, 500)
    await render(show(DOC({ id: 'd2' })))
    act(() => button('Try again')!.focus())
    act(() => button('Try again')!.click())
    await settle()
    expect(document.activeElement).toBe(panel())
  })

  it('finds an attached document that was sent in the meantime, and the other way round', async () => {
    replies = { '/api/dokumente/d1/original': () => new Response('a whole file') }
    await render(show(DOC()), 'c1')
    expect(paths).toEqual(['/api/chats/c1/dokumente/d1/original', '/api/dokumente/d1/original'])
    expect(host.querySelector('.fake-pdf')).not.toBeNull()
  })

  it('shows one answer as Word, Excel or PowerPoint', async () => {
    replies = {
      '/api/chats/c1/messages/a1/office/xlsx/tabellen?lang=en': () => json(SHEETS),
      '/api/chats/c1/messages/a1/office/pptx/slides?lang=en': () => json({ total: 2, slides: [1, 2].map((n) => ({ n, title: `Slide title ${n}`, blocks: [], pictures: 0, notes: '' })) }),
    }
    await render({ type: 'made', chatId: 'c1', messageId: 'a1', name: 'Answer', format: 'xlsx', seq: ++seq, opener: null })
    expect(host.querySelector('.sheet')!.textContent).toContain('Total')
    expect([...host.querySelectorAll('.dp-bar .seg__opt')].map((o) => o.textContent)).toEqual(['Word', 'Excel', 'PowerPoint'])
    expect(button('Download as Excel')).toBeDefined()
    act(() => [...host.querySelectorAll<HTMLElement>('.dp-bar .seg__opt')][2].click())
    await settle()
    expect([...host.querySelectorAll('.sv-title')].map((h) => h.textContent)).toEqual(['Slide title 1', 'Slide title 2'])
    act(() => button('Next slide')!.click())
    await settle()
    expect(host.querySelector<HTMLInputElement>('.dp-bar input')!.value).toBe('2')
    expect(button('Download as PowerPoint')).toBeDefined()
  })

  it('offers no copy and no new download where copying is off', async () => {
    setCopyOff(true)
    await render(show(DOC()))
    expect(host.querySelector<HTMLElement>('.fake-pdf')!.dataset.selectable).toBe('false')
    expect(host.querySelector('.dp-body')!.classList.contains('is-sealed')).toBe(true)
    expect(button('Download the document')).toBeUndefined()
    replies = { '/api/chats/c1/office/xlsx/tabellen?lang=en': () => json(SHEETS), '/api/chats/c1/messages/a1/office/xlsx/tabellen?lang=en': () => json(SHEETS) }
    await render({ type: 'made', chatId: 'c1', messageId: 'a1', name: 'Answer', format: 'xlsx', seq: ++seq, opener: null })
    expect(button('Download as Excel')).toBeUndefined()
    // the chat menu saves this file today, so it still can
    await render({ type: 'made', chatId: 'c1', messageId: null, name: 'Chat', format: 'xlsx', seq: ++seq, opener: null })
    expect(button('Download as Excel')).toBeDefined()
  })
})

describe('a file of a shared folder, opened at a passage', () => {
  const at = (more: Partial<KnowledgePassage>): KnowledgePassage =>
    ({ n: 1, name: 'x', rel: 'x', pfad: '/home/x/x', folder: 'o-1', path: 'a b/x', score: 1, text: '', ...more })
  const query = '?folder=o-1&path=a+b%2Fx&pfad=%2Fhome%2Fx%2Fx'
  const file = (kind: ChatDocument['kind'], passage: KnowledgePassage, original = true): PanelView =>
    ({ ...show(DOC({ id: passage.pfad, kind, original, pages_total: undefined })), passage, page: passage.seite ?? null }) as PanelView
  const scrolled = () => host.querySelector('.dp-text')!.scrollTop
  beforeEach(() => {
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      return { top: this.classList.contains('dp-mark') ? 900 - this.parentElement!.scrollTop : 0, right: 0 } as DOMRect
    })
  })

  it('shows a PDF on its page, straight from the folder', async () => {
    replies = { [`/api/sources/view/original${query}`]: () => new Response('a whole file') }
    await render(file('pdf', at({ seite: 7, text: 'Deposit' })), null)
    expect(host.querySelector<HTMLElement>('.fake-pdf')!.dataset).toMatchObject({ page: '7', marked: 'true' })
    expect(paths).toEqual([`/api/sources/view/original${query}`])
    // the model did not get this file, only the passage
    expect(host.textContent).not.toContain('Text for the model')
  })

  it('marks the lines of a text, and the paragraph of a laid out one', async () => {
    const lines = Array.from({ length: 450 }, (_, i) => `Line ${i + 1}`)
    lines.splice(299, 4, '# Deposit', '', 'The **deposit** is three months of rent.', '')
    replies = { [`/api/sources/view/original${query}`]: () => new Response(lines.join('\n')) }
    const passage = at({ zeile: 296, text: '# Deposit\n\nThe **deposit** is three months of rent.' })
    await render(file('txt', passage), null)
    expect([...host.querySelectorAll('.dp-mark')].map((e) => e.textContent)).toEqual([lines.slice(299, 302).join('\n')])
    expect(host.querySelector('.dp-text')!.textContent!.replaceAll('\n', '')).toBe(lines.join(''))
    expect(scrolled()).toBe(900)
    await render(null)
    await act(() => new Promise((r) => setTimeout(r, 260)))
    await render(file('md', { ...passage, text: '# Deposit\n\nThe **deposit** is three months of' }), null)
    expect([...host.querySelectorAll('.dp-mark')].map((e) => e.innerHTML)).toEqual(['Deposit', 'The <strong>deposit</strong> is three months of rent.'])
    expect(scrolled()).toBe(900)
  })

  it('marks nothing and says so when the file no longer has the passage', async () => {
    const lines = Array.from({ length: 450 }, (_, i) => `Line ${i + 1}`)
    replies = {
      [`/api/sources/view/original${query}`]: () => new Response(lines.join('\n')),
      [`/api/sources/view/text${query}`]: () => json({ truncated: false, pages: [{ n: 1, text: '# Rent\n\nIt is 950 euros.' }] }),
    }
    vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
      return { top: this.classList.contains('dp-spot') ? 700 - this.parentElement!.scrollTop : 0, right: 0 } as DOMRect
    })
    const passage = at({ zeile: 296, text: '# Rent\n\nIt is 900 euros.' })
    for (const kind of ['txt', 'md', 'doc'] as const) {
      await render(file(kind, passage), null)
      expect(host.querySelector('.dp-mark')).toBeNull()
      expect(host.querySelector('.dp-note--cut')!.textContent).toBe('The file no longer says this: “Rent It is 900 euros.” It was changed after Cloudfree Studio read it.')
      // the old line is the best place to look for what stands there now
      if (kind === 'txt') expect([host.querySelector('.dp-spot')!.textContent!.split('\n')[0], scrolled()]).toEqual(['Line 296', 700])
      await render(null)
      await act(() => new Promise((r) => setTimeout(r, 260)))
    }
    // it can stand in what a very long file leaves out here
    replies = { [`/api/sources/view/text${query}`]: () => json({ truncated: true, pages: [{ n: 1, text: 'The beginning' }] }) }
    await render(file('odt', passage), null)
    expect(host.textContent).toContain('The beginning')
    expect(host.querySelector('.dp-note--cut')).toBeNull()
  })

  it('shows the text of a file the page cannot draw, and quotes the passage where nothing leads to it', async () => {
    replies = {
      [`/api/sources/view/text${query}`]: () => json({ pages: [{ n: 1, text: 'One\nThe deposit is 900 euros.\nThree' }] }),
      [`/api/sources/view/original${query}`]: () => new Response('PK'),
    }
    await render(file('docx', at({ text: 'The deposit is 900 euros.' }), false), null)
    expect(host.textContent).toContain('Here is its text.')
    expect(host.querySelector('.dp-mark')!.textContent).toBe('The deposit is 900 euros.')
    await render(null)
    await act(() => new Promise((r) => setTimeout(r, 260)))
    replies = { [`/api/sources/view/tabellen${query}`]: () => json(SHEETS) }
    await render(file('xlsx', at({ text: 'Deposit\t900' })), null)
    expect(host.textContent).toContain('This passage is meant: “Deposit 900”')
  })

  it('marks the passage in the laid out text of an old Word file', async () => {
    replies = { [`/api/sources/view/text${query}`]: () => json({ truncated: false, pages: [{ n: 1, text: '# Rent\n\nIt is 900 euros.\n\n| Deposit | 2700 |\n\nEnd' }] }) }
    await render(file('doc', at({ text: 'It is 900 euros.\n\n| Deposit | 2700 |' })), null)
    expect([...host.querySelectorAll('.dp-mark')].map((e) => e.textContent)).toEqual(['It is 900 euros.', 'Deposit2700'])
    expect(host.textContent).not.toContain('This passage is meant')
  })
})

it('finds a passage again after the file has changed', () => {
  const text = ['intro', 'The deposit', 'is three months.', 'end', 'The deposit', 'is new.']
  expect(passageLines(text, { text: 'The deposit\nis three months.', zeile: 1 })).toEqual([1, 2])
  expect(passageLines(text, { text: 'The deposit', zeile: 6 })).toEqual([4, 4])
  expect(passageLines(text, { text: 'gone', zeile: 3 })).toBeNull()
  // a short first line that stands in other words is not the passage
  expect(passageLines(['January', 'x', 'Jan', 'rent'], { text: 'Jan\nrent', zeile: 1 })).toEqual([2, 3])
  // its beginning or a part of it has changed; a heading alone is not the passage
  const rent = ['# Rent', 'It is 900 euros a month.', 'Heating comes on top.', 'Cellar']
  expect(passageLines(['# Flat', '', ...rent.slice(1)], { text: rent.slice(0, 3).join('\n'), zeile: 1 })).toEqual([2, 3])
  expect(passageLines(['# Rent', 'Nothing is known.', 'Cellar'], { text: rent.slice(0, 3).join('\n'), zeile: 1 })).toBeNull()
  expect(passageLines(text, { text: 'gone' })).toBeNull()
  // a part of a CSV file repeats the first row of the table
  const table = ['Day;Sum', '1;10', '2;20', '3;30', '4;40']
  expect(passageLines(table, { text: 'Day;Sum\n3;30\n4;40', zeile: 4 })).toEqual([3, 4])
  expect(passageLines(table, { text: 'Day;Sum\n1;10', zeile: 1 })).toEqual([0, 1])
  // rows moved down by a new one, and rows that are gone
  expect(passageLines(['Day;Sum', '0;5', ...table.slice(1)], { text: 'Day;Sum\n3;30\n4;40', zeile: 4 })).toEqual([4, 5])
  expect(passageLines(table, { text: 'Day;Sum\n7;70\n8;80', zeile: 4 })).toBeNull()
})

const SHEETS: Sheets = {
  sheets: [{ name: 'Data', columns: [80, 60], rows: [{ n: 1, height: null, cells: [{ c: 0, text: 'Total', s: null }] }], truncated: false, gridlines: true }],
  styles: [], truncated: false, omitted: [],
}
