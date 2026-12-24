import { Fragment, useMemo, useRef, useState } from 'react'
import { useT } from '../i18n'
import { countDiff, diffLines, type DiffCount, type Part, type Row } from '../lib/diff'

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
  return <>{parts.map((part, i) => part.changed ? <Tag key={i}>{part.text}</Tag> : <Fragment key={i}>{part.text}</Fragment>)}</>
}

/** Two texts side by side. Differences carry a sign and a word, never colour alone. */
export function DiffView({ before, after, label }: { before: string; after: string; label: string }) {
  const t = useT()
  const rows = useMemo(() => diffLines(before, after), [before, after])
  const count = useMemo(() => countDiff(rows), [rows])
  // the first row of each run of differences
  const stops = useMemo(() => rows.flatMap((row, i) => row.kind !== 'same' && rows[i - 1]?.kind !== row.kind
    && (i === 0 || rows[i - 1].kind === 'same') ? [i] : []), [rows])
  const [only, setOnly] = useState(true)
  const [shown, setShown] = useState(PAGE)
  const [at, setAt] = useState(-1)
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

  function go(step: number) {
    const next = (at + step + stops.length) % stops.length
    setAt(next)
    const place = visible.findIndex(item => item.i === stops[next])
    if (place >= shown) setShown(place + PAGE)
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
    {stops.length > 0 && <div className="diff__scroll">
      <table ref={table} aria-label={label}>
        <thead className="sr-only"><tr><th>{t('work.texts.before')}</th><th>{t('work.texts.after')}</th></tr></thead>
        <tbody>
          {visible.slice(0, shown).map(({ row, i, hidden }) => hidden
            ? <tr key={i} className="diff__skip"><td colSpan={2}>{t('work.texts.skipped', { count: hidden })}</td></tr>
            : <DiffRow key={i} row={row} i={i} />)}
        </tbody>
      </table>
    </div>}
    {visible.length > shown && <button type="button" className="btn btn--ghost btn--sm" onClick={() => setShown(shown + PAGE)}>
      {t('work.texts.more', { count: visible.length - shown })}</button>}
  </div>
}

function DiffRow({ row, i }: { row: Row; i: number }) {
  const t = useT()
  const name = { same: '', added: t('work.texts.rowAdded'), removed: t('work.texts.rowRemoved'), changed: t('work.texts.rowChanged') }[row.kind]
  const cell = (n: number, sign: string, content: React.ReactNode, side = '') =>
    <td className={sign ? 'diff__' + (sign === '+' ? 'in' : 'out') : undefined}>
      <span className="diff__no" aria-hidden="true">{n}</span>
      <span className="diff__sign" aria-hidden="true">{sign}</span>
      {/* the sign and the colour in words */}
      <span className="sr-only">{[name, side, t('work.texts.line', { n })].filter(Boolean).join(', ')}: </span>
      <span className="diff__text">{content}</span>
    </td>
  const empty = <td className="diff__none" />
  return <tr data-row={i} tabIndex={-1}>
    {row.kind === 'same' ? <>{cell(row.left, '', row.text)}{cell(row.right, '', row.text)}</>
      : row.kind === 'removed' ? <>{cell(row.left, '−', <del>{row.text}</del>)}{empty}</>
      : row.kind === 'added' ? <>{empty}{cell(row.right, '+', <ins>{row.text}</ins>)}</>
      : <>{cell(row.left, '−', <Words parts={row.before} as="del" />, t('work.texts.was'))}
          {cell(row.right, '+', <Words parts={row.after} as="ins" />, t('work.texts.now'))}</>}
  </tr>
}
