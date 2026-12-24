import { useDeferredValue, useId } from 'react'
import { useT } from '../i18n'
import { useDraft } from '../lib/drafts'
import { diffLines } from '../lib/diff'
import { STEP_CHARS } from '../lib/step'
import { DiffView } from './DiffView'
import { FileField } from './FileField'

const MAX = 2_000_000

/** The differences as text for the model: marked lines, without the unchanged rest. */
export function diffText(before: string, after: string): string {
  const mark = (sign: string, parts: { text: string }[]) => sign + ' ' + parts.map(part => part.text).join('')
  return diffLines(before, after).flatMap(row => row.kind === 'same' ? []
    : row.kind === 'changed' ? [mark('-', row.before), mark('+', row.after)]
    : [mark(row.kind === 'added' ? '+' : '-', [row])]).join('\n')
}

/** Compares two documents or two versions of one. Works without a model. */
export function CompareTexts({ source, busy, blocked, read, fail, explain }: {
  source: string
  busy: boolean
  /** Why the model may not explain the differences, null: it may. */
  blocked: string | null
  /** Text of a chosen file (text file or, where possible, image and PDF). */
  read: (file: File) => Promise<string>
  fail: (error: unknown) => void
  explain: (text: string) => void
}) {
  const t = useT()
  const why = useId()
  const [before, setBefore] = useDraft('work.before')
  const [after, setAfter] = useDraft('work.after')
  // typing stays quick while a long comparison is being worked out
  const left = useDeferredValue(before), right = useDeferredValue(after)

  const side = (label: string, value: string, set: (text: string) => void) => {
    const take = (file?: File) => {
      if (!file) return
      read(file).then(text => {
        if (text.length > MAX) throw Error(t('work.texts.tooLarge'))
        set(text)
      }).catch(fail)
    }
    return <div>
      <label>{label}
        <textarea rows={8} spellCheck={false} value={value} onChange={e => set(e.target.value)}
          onDragOver={e => { if (e.dataTransfer.types.includes('Files')) e.preventDefault() }}
          onDrop={e => { if (e.dataTransfer.files[0]) { e.preventDefault(); take(e.dataTransfer.files[0]) } }} />
      </label>
      <div className="library-tools">
        <FileField label={t('work.texts.open')} name={label + ' · ' + t('work.texts.open')} disabled={busy} onFiles={([file]) => take(file)} />
        <button type="button" className="btn btn--ghost btn--sm" disabled={!source} aria-label={label + ' · ' + t('work.texts.takeSource')}
          onClick={() => set(source)}>{t('work.texts.takeSource')}</button>
      </div>
    </div>
  }
  const ready = !!(left && right)
  const changes = ready && left !== right ? diffText(left, right) : ''
  const reason = blocked ?? (changes.length > STEP_CHARS ? t('work.error.tooLong') : null)
  return <section className="text-tool">
    <h3>{t('work.texts.title')}</h3>
    <p>{t('work.texts.hint')}</p>
    <div className="text-pair">
      {side(t('work.texts.before'), before, setBefore)}
      {side(t('work.texts.after'), after, setAfter)}
    </div>
    <button type="button" className="btn btn--ghost btn--sm" disabled={!before && !after}
      onClick={() => { setBefore(after); setAfter(before) }}>{t('work.texts.swap')}</button>
    {ready && <DiffView before={left} after={right} label={t('work.texts.title')} />}
    {changes && <>
      <button type="button" className="btn btn--secondary" disabled={busy || !!reason} aria-describedby={reason ? why : undefined}
        onClick={() => explain(changes)}>{t('work.texts.explain')}</button>
      {reason && <p id={why}>{reason}</p>}
    </>}
  </section>
}
