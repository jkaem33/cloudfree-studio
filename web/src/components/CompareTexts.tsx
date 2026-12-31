import { useDeferredValue, useMemo } from 'react'
import { useT } from '../i18n'
import { useDraft } from '../lib/drafts'
import { diffLines, sameLineEnds } from '../lib/diff'
import { sentencesOf } from '../lib/readFiles'
import { STEP_CHARS } from '../lib/step'
import { DiffView } from './DiffView'
import { Go } from './ToolPane'
import { WorkText, type Put } from './WorkText'

const MAX = 2_000_000

/** The differences as text for the model: marked lines, without the unchanged rest. */
export function diffText(before: string, after: string): string {
  const mark = (sign: string, parts: { text: string }[]) => sign + ' ' + parts.map(part => part.text).join('')
  return diffLines(sameLineEnds(before), sameLineEnds(after)).flatMap(row => row.kind === 'same' ? []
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
  const [before, setBefore] = useDraft('work.before')
  const [after, setAfter] = useDraft('work.after')
  // typing stays quick while a long comparison is being worked out
  const left = useDeferredValue(before), right = useDeferredValue(after)

  const side = (label: string, value: string, set: Put, start: string) => {
    const take = ([file]: File[]) => void read(file).then(text => {
      if (text.length > MAX) throw Error(t('work.texts.tooLarge'))
      set(() => sentencesOf(file, text))
    }).catch(fail)
    return <WorkText label={label} placeholder={t('work.texts.drop')} rows={9} value={value} put={set} take={take} multiple={false} code disabled={busy}
      add={{ label: t('work.texts.open'), name: label + ' · ' + t('work.texts.open') }}>
      {source && source !== value && !value && <button type="button" className="btn btn--ghost btn--sm" disabled={busy} aria-label={label + ' · ' + t('work.texts.takeSource')}
        onClick={() => set(() => source)}>{t('work.texts.takeSource')}</button>}
      {start && !value && <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => { setBefore(t('work.texts.example.before')); setAfter(t('work.texts.example.after')) }}>{start}</button>}
    </WorkText>
  }
  const ready = !!(left && right)
  // the workspace draws this again and again, also while another tool is shown
  const changes = useMemo(() => left && right && left !== right ? diffText(left, right) : '', [left, right])
  const reason = blocked ?? (changes.length > STEP_CHARS ? t('work.error.tooLong') : null)
  return <section className="text-tool">
    <header className="tool-head"><h3>{t('work.texts.title')}</h3><p>{t('work.texts.hint')}</p></header>
    <div className="text-pair">
      {side(t('work.texts.before'), before, setBefore, before || after ? '' : t('work.texts.try'))}
      {side(t('work.texts.after'), after, setAfter, '')}
    </div>
    {ready ? <>
      <DiffView before={left} after={right} label={t('work.texts.title')} />
      <div className="library-tools">
        {changes && <Go label={t('work.texts.explain')} disabled={busy} why={reason} onClick={() => explain(changes)} />}
        <button type="button" className="btn btn--ghost" disabled={busy} onClick={() => { setBefore(after); setAfter(before) }}>{t('work.texts.swap')}</button>
      </div>
    </> : <p className="tool-note" role="status">{t(before || after ? 'work.texts.oneMore' : 'work.texts.wait')}</p>}
  </section>
}
