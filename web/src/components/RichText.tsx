import { useEffect, useEffectEvent, useImperativeHandle, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from 'react'
import { createPortal } from 'react-dom'
import { Bold, ChevronDown, Italic, List, ListOrdered, Table2 } from 'lucide-react'
import { useT } from '../i18n'
import { mightHaveMath } from '../lib/math'
import { addTable, breakLine, changeTable, eraseBeside, lookAt, nextCell, setLine, setList, tickNewItem, tidy, type Look, type TableStep } from '../lib/richCommands'
import { isMarkdown, markdownOf, parser, RichPage, undrawn } from '../lib/richText'
import { loadMath, Markdown, useMath } from './Markdown'
import { cx, IconButton } from './ui'

export interface RichTextHandle {
  /** Marks a part of the text on the page and brings it into view. */
  select(from: number, to: number): void
}

const PLAIN: Look = { line: 'p', bold: false, italic: false, list: null, table: false, head: false }
const LINES = ['p', 'h1', 'h2', 'h3'] as const
const TABLE: TableStep[] = ['addRow', 'addColumn', 'dropRow', 'dropColumn']
const MARK = 'studio-passage'
type Registry = { set: (name: string, mark: unknown) => void; delete: (name: string) => void }
/** The part keeps its colour while the cursor is in another field. */
const paint = (range: Range | null) => {
  const { CSS: css, Highlight: Make } = globalThis as unknown as { CSS?: { highlights?: Registry }; Highlight?: new (range: Range) => unknown }
  if (range && Make) css?.highlights?.set(MARK, new Make(range))
  else css?.highlights?.delete(MARK)
}

/** A text to read and write as it will look, with the usual buttons. It comes and goes as Markdown. */
export function RichText({ ref, text, label, locked, onWrite, onMark, bar }: {
  ref: Ref<RichTextHandle>
  text: string
  label: string
  locked: boolean
  /** `at`: where the cursor stands in the text now; `typed`: one of many small changes in a row. */
  onWrite: (text: string, at: number, typed: boolean) => void
  /** The selected part of the text; twice the same number: nothing is selected. */
  onMark: (from: number, to: number) => void
  /** The row above the page, with the buttons put into it. */
  bar: (buttons: ReactNode) => ReactNode
}) {
  const t = useT()
  const root = useRef<HTMLDivElement>(null)
  const page = useRef<RichPage>(null)
  /** The text that stands on the page. */
  const shown = useRef('')
  const last = useRef<Range>(null)
  const [pieces, setPieces] = useState<RichPage['pieces']>([])
  const [look, setLook] = useState<Look>(PLAIN)
  const math = useMath(mightHaveMath(text))
  const drawn = useRef<typeof math>(null)

  const put = (range: Range | null, focus = true) => {
    if (!range) return
    if (focus) root.current?.focus({ preventScroll: true })
    const selection = getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    last.current = range
  }
  /** Where the person is on the page; null: nowhere yet. */
  const here = () => {
    const selection = getSelection()
    const range = selection?.rangeCount ? selection.getRangeAt(0) : null
    return range && root.current?.contains(range.commonAncestorContainer) ? range : last.current?.startContainer.isConnected ? last.current : null
  }

  // what is written on the page comes back here as `text` and is there already
  useLayoutEffect(() => {
    const box = root.current!
    const again = page.current !== null && shown.current === text
    if (again && drawn.current === math) return
    drawn.current = math
    const at = again && document.activeElement === box ? here() : null
    const place = at && page.current!.sourceOf(at, text)
    page.current = new RichPage(box, parser(math?.remark))
    page.current.show(text)
    shown.current = text
    setPieces(page.current.pieces)
    if (place) put(page.current.rangeOf(...place, text))
  }, [text, math])

  const looked = () => {
    const selection = getSelection()
    const range = selection?.rangeCount ? selection.getRangeAt(0) : null
    const box = root.current
    if (!box || !range || !box.contains(range.commonAncestorContainer)) return
    last.current = range.cloneRange()
    const now = lookAt(box, range)
    // a mark that is switched on for the next words stands nowhere yet
    if (range.collapsed && now.line === 'p') {
      now.bold = document.queryCommandState?.('bold') ?? now.bold
      now.italic = document.queryCommandState?.('italic') ?? now.italic
    }
    setLook(now)
    const part = page.current?.sourceOf(tidy(box, range), shown.current)
    if (part && !locked) onMark(...part)
  }
  const follow = useEffectEvent(looked)
  const wrote = (typed: boolean) => {
    const box = root.current!
    if (!box.firstChild) box.innerHTML = '<p><br></p>'
    const next = page.current!.read()
    const range = here()
    const at = range ? page.current!.sourceOf(range, next)?.[1] : undefined
    const changed = next !== shown.current
    shown.current = next
    if (changed) onWrite(next, at ?? next.length, typed)
    looked()
  }

  /** One press of a button. */
  const run = (change: (box: HTMLElement, range: Range) => Range | void) => {
    const box = root.current!
    let range = here()
    if (!range) {
      range = document.createRange()
      range.selectNodeContents(box.lastElementChild ?? box)
      range.collapse(false)
    }
    put(range)
    const after = change(box, range)
    if (after) put(after)
    wrote(false)
  }
  const newLine = useEffectEvent(() => run((box, range) => {
    if (!range.collapsed) document.execCommand('delete')
    const at = here() ?? range
    if (lookAt(box, at).line === 'p') return breakLine(at)
    document.execCommand('insertParagraph') // a heading is one line
  }))

  useEffect(() => {
    const box = root.current!
    const before = (event: InputEvent) => {
      // the browser would write a sign that is only a space in Markdown
      if (event.inputType === 'insertLineBreak') {
        event.preventDefault()
        newLine()
      }
      // underlines and colours have no place in an answer, and the page has its own way back
      if (/^format(?!Bold|Italic|StrikeThrough)|^history/.test(event.inputType)) event.preventDefault()
    }
    const moved = () => follow()
    document.execCommand?.('defaultParagraphSeparator', false, 'p')
    box.addEventListener('beforeinput', before)
    document.addEventListener('selectionchange', moved)
    return () => {
      box.removeEventListener('beforeinput', before)
      document.removeEventListener('selectionchange', moved)
      paint(null)
    }
  }, [])

  useImperativeHandle(ref, () => ({
    select(from, to) {
      const range = page.current?.rangeOf(from, to, shown.current)
      if (!range) return
      put(range)
      const at = range.startContainer.nodeType === 1 ? range.startContainer as HTMLElement : range.startContainer.parentElement
      at?.scrollIntoView?.({ block: 'nearest' })
      looked()
    },
  }))

  const mark = (command: 'bold' | 'italic') => run(() => {
    document.execCommand?.('styleWithCSS', false, 'false')
    document.execCommand?.(command)
  })
  const copy = () => {
    const range = here()
    if (range) setTimeout(undrawn(root.current!, range)) // once the browser has taken what is selected
  }
  const paste = async (event: React.ClipboardEvent) => {
    event.preventDefault()
    if (locked) return
    const html = event.clipboardData.getData('text/html')
    const words = event.clipboardData.getData('text/plain')
    const range = here()
    // a page of its own: nothing in it loads or runs
    const md = range && lookAt(root.current!, range).table ? ''
      : html ? markdownOf(new DOMParser().parseFromString(html, 'text/html').body.childNodes)
        : isMarkdown(words) ? words : ''
    const plugins = math ?? (mightHaveMath(md) ? await loadMath().catch(() => null) : null)
    page.current!.parse = parser(plugins?.remark)
    const box = document.createElement('div')
    if (md) new RichPage(box, page.current!.parse).show(md)
    if (box.lastElementChild?.matches('p') && !box.lastElementChild.textContent) box.lastElementChild.remove()
    const only = box.children.length === 1 && box.firstElementChild!.matches('p')
    if (box.children.length) document.execCommand('insertHTML', false, only ? box.firstElementChild!.innerHTML : box.innerHTML)
    else if (words) document.execCommand('insertText', false, words)
    // what came is built like the rest of the page, with its formulas and code
    const at = here()
    const text = page.current!.read()
    const place = at ? page.current!.sourceOf(at, text)?.[1] ?? text.length : text.length
    page.current!.show(text)
    setPieces(page.current!.pieces)
    put(page.current!.rangeOf(place, place, text))
    wrote(false)
  }
  const keys = (event: React.KeyboardEvent) => {
    const range = here()
    if (!range || event.nativeEvent.isComposing) return
    const { table } = lookAt(root.current!, range)
    if (!table && (event.key === 'Backspace' || event.key === 'Delete')) {
      const beside = eraseBeside(root.current!, range, event.key === 'Backspace')
      if (beside) event.preventDefault()
      if (beside) run(() => beside)
    }
    if (!table || (event.key !== 'Enter' && event.key !== 'Tab') || (event.key === 'Enter' && event.shiftKey)) return
    const next = nextCell(range, event.key === 'Enter' ? 'down' : event.shiftKey ? 'back' : 'on')
    if (!next && event.key === 'Tab') return // out of the last cell, and out of the page
    event.preventDefault()
    if (next) put(next)
    else run((_, at) => changeTable(at, 'addRow'))
  }

  const stay = (event: React.MouseEvent) => event.preventDefault() // the selection
  const button = (name: string, icon: ReactNode, on: boolean, press: () => void, off = false) => (
    <IconButton label={name} size="sm" className={cx(on && 'is-on')} aria-pressed={on} disabled={locked || off} onMouseDown={stay} onClick={press}>{icon}</IconButton>
  )
  const size = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const
  const line = LINES.find((one) => one === look.line) ?? 'h3'
  const words = !look.list
  return (
    <>
      {bar(
        <div className="rich-bar" role="group" aria-label={t('chatTools.editor.format')}>
          {!look.table && <div className={cx('chip-select', (locked || !words) && 'is-off')}>
            <span className="chip-select__label" aria-hidden>{t(`chatTools.editor.line.${line}`)}</span>
            <ChevronDown width={14} height={14} aria-hidden className="chip-select__chev" />
            <select aria-label={t('chatTools.editor.lines')} value={line} disabled={locked || !words} onChange={(event) => { const tag = event.target.value; run((box, range) => setLine(box, range, tag)) }}>
              {LINES.map((one) => <option key={one} value={one}>{t(`chatTools.editor.line.${one}`)}</option>)}
            </select>
          </div>}
          {button(t('chatTools.editor.bold'), <Bold {...size} />, look.bold, () => mark('bold'), look.line !== 'p')}
          {button(t('chatTools.editor.italic'), <Italic {...size} />, look.italic, () => mark('italic'), look.line !== 'p')}
          {!look.table && (
            <>
              {button(t('chatTools.editor.list'), <List {...size} />, look.list === 'ul', () => run((box, range) => setList(box, range, 'ul')))}
              {button(t('chatTools.editor.numbered'), <ListOrdered {...size} />, look.list === 'ol', () => run((box, range) => setList(box, range, 'ol')))}
              <IconButton label={t('chatTools.editor.table')} size="sm" disabled={locked} onMouseDown={stay} onClick={() => run(addTable)}><Table2 {...size} /></IconButton>
            </>
          )}
          {look.table && TABLE.map((step) => (
            <button key={step} type="button" className="btn btn--ghost btn--sm" disabled={locked || (step === 'dropRow' && look.head)} onMouseDown={stay} onClick={() => run((_, range) => changeTable(range, step))}>
              {t(`chatTools.editor.${step}`)}
            </button>
          ))}
        </div>,
      )}
      <div
        ref={root}
        className="md rich"
        role="textbox"
        aria-multiline="true"
        aria-label={label}
        aria-readonly={locked}
        tabIndex={0}
        contentEditable={!locked}
        suppressContentEditableWarning
        onInput={(event) => {
          const { inputType } = event.nativeEvent as InputEvent
          const range = here()
          if (inputType === 'insertParagraph' && range) tickNewItem(range)
          wrote(/^(insertText|insertComposition|deleteContent)/.test(inputType ?? ''))
        }}
        onClick={(event) => { if (locked && event.target instanceof HTMLInputElement) event.preventDefault() }}
        onCopy={copy}
        onCut={copy}
        onPaste={(event) => void paste(event)}
        onKeyDown={keys}
        onDragStart={(event) => event.preventDefault()}
        onDrop={(event) => event.preventDefault()}
        onFocus={() => paint(null)}
        onBlur={() => { if (last.current && !last.current.collapsed && last.current.startContainer.isConnected) paint(tidy(root.current!, last.current)) }}
      />
      {pieces.map(({ el, md }, i) => createPortal(<span title={t('chatTools.editor.piece')}><Markdown text={md} /></span>, el, `${i}`))}
    </>
  )
}
