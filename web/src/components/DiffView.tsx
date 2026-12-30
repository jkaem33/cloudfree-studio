import { Fragment, useMemo, useRef, useState } from 'react'
import { MessageSquarePlus } from 'lucide-react'
import { useT } from '../i18n'
import type { LineComment } from '../lib/codeFiles'
import { countDiff, diffLines, sameLineEnds, type DiffCount, type Part, type Row } from '../lib/diff'
import { hidesText, plain } from '../lib/plainText'
import './review.css'

/** Unchanged lines shown around a difference. */
const CONTEXT = 3
/** Rows built at once: a table with many thousand rows would block the window. */
const PAGE = 1500

export function DiffSummary({ count }: { count: DiffCount }) {
  const t = useT()
  if (!count.added && !count.removed && !count.changed) return <>{t('work.texts.same')}</>
  return <>{(['changed', 'added', 'removed'] as const).filter(kind => count[kind])
    .map(kind => t(`work.texts.${kind}`, { count: count[kind] })).join(' · ')}</>
}

function Words({ parts, as: Tag }: { parts: Part[]; as: 'ins' | 'del' }) {
  return <>{parts.map((part, i) => part.changed ? <Tag key={i}>{plain(part.text)}</Tag> : <Fragment key={i}>{plain(part.text)}</Fragment>)}</>
}

/** For a proposal of the model: the person takes or leaves each changed place and comments single lines. */
export interface Review {
  /** Changed places the person does not want, by their number from 0 (the order of `placesOf`). */
  left: ReadonlySet<number>
  toggle: (place: number) => void
  comments: LineComment[]
  /** Without a text the comment goes away. */
  comment: (comment: LineComment) => void
  disabled?: boolean
}

const textOf = (row: Row) => row.kind === 'changed' ? row.after.map(part => part.text).join('') : row.text

/** The line a comment on this row belongs to. */
const lineOf = (row: Row): Omit<LineComment, 'text'> => row.kind === 'removed' ? { side: 'old', line: row.left, quote: row.text }
  : { side: 'new', line: row.right, quote: textOf(row) }

/** Two texts side by side. Differences carry a sign and a word, never colour alone, and signs that hide or turn text are spelled out. */
export function DiffView({ before, after, label, review }: { before: string; after: string; label: string; review?: Review }) {
  const t = useT()
  const deciding = !!review
  // the places of a review go by the lines as they are stored
  const rows = useMemo(() => deciding ? diffLines(before, after) : diffLines(sameLineEnds(before), sameLineEnds(after)), [before, after, deciding])
  const count = useMemo(() => countDiff(rows), [rows])
  const hides = useMemo(() => rows.some(row => (row.kind === 'added' || row.kind === 'changed') && hidesText(textOf(row))), [rows])
  // the first row of each run of differences
  const stops = useMemo(() => rows.flatMap((row, i) => row.kind !== 'same' && rows[i - 1]?.kind !== row.kind
    && (i === 0 || rows[i - 1].kind === 'same') ? [i] : []), [rows])
  /** The number of the changed place each row belongs to. */
  const place = useMemo(() => {
    const numbers = new Map(stops.map((i, n) => [i, n]))
    let n = -1
    return rows.map((row, i) => { n = numbers.get(i) ?? n; return row.kind === 'same' ? -1 : n })
  }, [rows, stops])
  const [only, setOnly] = useState(true)
  const [shown, setShown] = useState(PAGE)
  const [at, setAt] = useState(-1)
  // the row the arrow keys are on, and the one with an open comment field
  const [line, setLine] = useState(-1)
  const [writing, setWriting] = useState(-1)
  const table = useRef<HTMLTableElement>(null)

  const near = useMemo(() => {
    const keep = new Uint8Array(rows.length)
    rows.forEach((row, i) => {
      if (row.kind !== 'same') keep.fill(1, Math.max(0, i - CONTEXT), i + CONTEXT + 1)
    })
    return keep
  }, [rows])
  const visible = rows.flatMap((row, i): { row: Row; i: number; hidden: number }[] => {
    if (!only || near[i]) return [{ row, i, hidden: 0 }]
    if (i && !near[i - 1]) return []
    let end = i
    while (end < rows.length && !near[end]) end++
    return [{ row, i, hidden: end - i }]
  })

  const choices = visible.filter(item => !item.hidden)
  const focused = choices.some(item => item.i === line) ? line : choices[0]?.i
  function focus(i: number) {
    setLine(i)
    requestAnimationFrame(() => table.current?.querySelector<HTMLElement>(`[data-row="${i}"]`)?.focus())
  }
  function keys(e: React.KeyboardEvent<HTMLTableRowElement>, i: number) {
    if (e.target !== e.currentTarget || e.metaKey || e.ctrlKey || e.altKey) return
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key]
    if (step) {
      e.preventDefault()
      const next = choices[choices.findIndex(item => item.i === i) + step]
      if (next) focus(next.i)
    } else if (e.key === 'Enter' && !review?.disabled) {
      e.preventDefault()
      setWriting(i)
    }
  }

  function go(step: number) {
    const next = (at + step + stops.length) % stops.length
    setAt(next)
    const row = visible.findIndex(item => item.i === stops[next])
    if (row >= shown) setShown(row + PAGE)
    requestAnimationFrame(() => {
      const row = table.current?.querySelector<HTMLElement>(`[data-row="${stops[next]}"]`)
      row?.focus({ preventScroll: true })
      row?.scrollIntoView({ block: 'center' })
    })
  }

  return <div className="diff">
    <div className="library-tools">
      <strong role="status"><DiffSummary count={count} /></strong>
      {stops.length > 0 && <>
        <button type="button" className="btn btn--secondary btn--sm" onClick={() => go(at < 0 ? 0 : -1)}>{t('work.texts.previous')}</button>
        <button type="button" className="btn btn--secondary btn--sm" onClick={() => go(1)}>{t('work.texts.next')}</button>
        {at >= 0 && at < stops.length && <span>{t('work.texts.position', { n: at + 1, total: stops.length })}</span>}
        <label><input type="checkbox" checked={only} onChange={e => setOnly(e.target.checked)} /> {t('work.texts.only')}</label>
      </>}
    </div>
    {hides && <p className="diff__hides">{t('work.texts.hides')}</p>}
    {review && stops.length > 0 && <p className="diff__how">{t(stops.length > 1 ? 'agent.review.howPlaces' : 'agent.review.how')}</p>}
    {stops.length > 0 && <div className="diff__scroll">
      <table ref={table} aria-label={plain(label)}>
        <thead className="sr-only"><tr><th>{t('work.texts.before')}</th><th>{t('work.texts.after')}</th></tr></thead>
        <tbody>
          {visible.slice(0, shown).map(({ row, i, hidden }) => hidden
            ? <tr key={i} className="diff__skip"><td colSpan={2}>{t('work.texts.skipped', { count: hidden })}</td></tr>
            : !review ? <DiffRow key={i} row={row} i={i} />
            : <Fragment key={i}>
                {stops.length > 1 && place[i] >= 0 && stops[place[i]] === i && <tr className="diff__place"><td colSpan={2}><label>
                  <input type="checkbox" disabled={review.disabled} checked={!review.left.has(place[i])} onChange={() => review.toggle(place[i])} />
                  {' '}{t('agent.review.take', { n: place[i] + 1, total: stops.length })}</label></td></tr>}
                <DiffRow row={row} i={i} focusable={i === focused} left={review.left.has(place[i])}
                  onKeyDown={e => keys(e, i)} onFocus={() => setLine(i)}
                  comment={review.disabled ? undefined : () => { setLine(i); setWriting(i) }} />
                <Comments row={row} writing={writing === i} review={review} open={() => setWriting(i)} close={() => { setWriting(-1); focus(i) }} />
              </Fragment>)}
        </tbody>
      </table>
    </div>}
    {visible.length > shown && <button type="button" className="btn btn--ghost btn--sm" onClick={() => setShown(shown + PAGE)}>
      {t('work.texts.more', { count: visible.length - shown })}</button>}
  </div>
}

/** The comment on a line, under it: as text, or the field to write it. */
function Comments({ row, writing, review, open, close }: { row: Row; writing: boolean; review: Review; open: () => void; close: () => void }) {
  const t = useT()
  const line = lineOf(row)
  const saved = review.comments.find(c => c.side === line.side && c.line === line.line)
  const [text, setText] = useState('')
  const [started, start] = useState(false)
  if (writing !== started) {
    start(writing)
    if (writing) setText(saved?.text ?? '')
  }
  if (!writing && !saved) return null
  const name = t('agent.review.comment', { line: line.line })
  const save = () => { review.comment({ ...line, text: text.trim() }); close() }
  return <tr className="diff__comment"><td colSpan={2}>
    {writing ? <>
      <textarea aria-label={name} placeholder={t('agent.review.placeholder')} rows={2} maxLength={1000} value={text} autoFocus
        onChange={e => setText(e.target.value)}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return
          if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close() }
          if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); save() }
        }} />
      <span className="library-tools">
        <button type="button" className="btn btn--secondary btn--sm" disabled={!text.trim() && !saved} onClick={save}>{t('agent.review.save')}</button>
        <button type="button" className="btn btn--ghost btn--sm" onClick={close}>{t('agent.review.cancel')}</button>
      </span>
    </> : <>
      <p><strong>{name}</strong> {saved!.text}</p>
      {!review.disabled && <span className="library-tools">
        <button type="button" className="btn btn--ghost btn--sm" onClick={open}>{t('agent.review.edit')}</button>
        <button type="button" className="btn btn--ghost btn--sm" onClick={() => { review.comment({ ...line, text: '' }); close() }}>{t('agent.review.remove')}</button>
      </span>}
    </>}
  </td></tr>
}

function DiffRow({ row, i, focusable, left, comment, onKeyDown, onFocus }: {
  row: Row
  i: number
  focusable?: boolean
  /** The person leaves this change out. */
  left?: boolean
  comment?: () => void
  onKeyDown?: React.KeyboardEventHandler<HTMLTableRowElement>
  onFocus?: () => void
}) {
  const t = useT()
  const name = { same: '', added: t('work.texts.rowAdded'), removed: t('work.texts.rowRemoved'), changed: t('work.texts.rowChanged') }[row.kind]
  const button = comment && <button type="button" className="diff__add" tabIndex={-1} title={t('agent.review.comment', { line: lineOf(row).line })}
    aria-label={t('agent.review.comment', { line: lineOf(row).line })} onClick={comment}><MessageSquarePlus size={14} aria-hidden /></button>
  const cell = (n: number, sign: string, content: React.ReactNode, side = '', last = true) =>
    <td className={sign ? 'diff__' + (sign === '+' ? 'in' : 'out') : undefined}>
      <span className="diff__no" aria-hidden="true">{n}</span>
      <span className="diff__sign" aria-hidden="true">{sign}</span>
      {/* the sign and the colour in words */}
      <span className="sr-only">{[name, side, t('work.texts.line', { n })].filter(Boolean).join(', ')}: </span>
      <span className="diff__text">{content}</span>
      {last && button}
    </td>
  const empty = <td className="diff__none" />
  return <tr data-row={i} tabIndex={focusable ? 0 : -1} className={left ? 'diff__left' : undefined} onKeyDown={onKeyDown} onFocus={onFocus}
    // a click on a line, not the end of marking text
    onClick={comment && (e => { if (!(e.target as Element).closest('button') && getSelection()?.isCollapsed !== false) comment() })}>
    {row.kind === 'same' ? <>{cell(row.left, '', plain(row.text), '', false)}{cell(row.right, '', plain(row.text))}</>
      : row.kind === 'removed' ? <>{cell(row.left, '−', <del>{plain(row.text)}</del>)}{empty}</>
      : row.kind === 'added' ? <>{empty}{cell(row.right, '+', <ins>{plain(row.text)}</ins>)}</>
      : <>{cell(row.left, '−', <Words parts={row.before} as="del" />, t('work.texts.was'), false)}
          {cell(row.right, '+', <Words parts={row.after} as="ins" />, t('work.texts.now'))}</>}
  </tr>
}
