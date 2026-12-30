import { useState } from 'react'
import { ChevronRight, FoldVertical, Pencil, Square, Undo2 } from 'lucide-react'
import { flowApi, type CondensedPart } from '../api/flow'
import type { CondenseRun } from '../state/condense'
import { errorText } from '../state/studio'
import { integer } from '../lib/format'
import { useT } from '../i18n'
import { Markdown } from './Markdown'
import { ErrorNote, Spinner, cx, useToast } from './ui'
import './chat-flow.css'

/** After the last message of a condensed part: what the model reads instead, to correct or undo. */
export function CondensedCard({ chat, part, disabled, onChanged }: { chat: string; part: CondensedPart; disabled: boolean; onChanged: () => void }) {
  const t = useT()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [edit, setEdit] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const act = async (run: () => Promise<unknown>, said?: string) => {
    setBusy(true)
    try {
      await run()
      setEdit(null)
      if (said) toast(said)
      onChanged()
    } catch (err) {
      toast(errorText(err), 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <aside className="condensed" aria-label={t(part.auto ? 'flow.condense.cardAuto' : 'flow.condense.card', { count: part.messages })}>
      <div className="condensed__head">
        <FoldVertical width={15} height={15} strokeWidth={1.75} aria-hidden />
        <strong>{t(part.auto ? 'flow.condense.cardAuto' : 'flow.condense.card', { count: part.messages })}</strong>
      </div>
      <p className="condensed__note">{t('flow.condense.cardNote', { tokens: integer(part.saved) })}</p>
      <div className="condensed__actions">
        <button type="button" className="btn btn--ghost btn--xs" aria-expanded={open} onClick={() => { setOpen(!open); setEdit(null) }}>
          <ChevronRight width={13} height={13} aria-hidden className={cx('condensed__chev', open && 'is-open')} />
          {t(open ? 'flow.condense.hide' : 'flow.condense.show')}
        </button>
        <button type="button" className="btn btn--ghost btn--xs" disabled={busy || disabled} onClick={() => void act(() => flowApi.undo(chat, part.id), t('flow.condense.undone'))}>
          <Undo2 width={13} height={13} strokeWidth={1.75} aria-hidden />
          {t('flow.condense.undo')}
        </button>
      </div>
      {open && (edit === null ? (
        <div className="condensed__text">
          <Markdown text={part.text} />
          <button type="button" className="btn btn--ghost btn--xs" disabled={disabled} onClick={() => setEdit(part.text)}>
            <Pencil width={13} height={13} strokeWidth={1.75} aria-hidden />
            {t('flow.condense.edit')}
          </button>
        </div>
      ) : (
        <form className="condensed__edit" onSubmit={(e) => { e.preventDefault(); void act(() => flowApi.correct(chat, part.id, edit)) }}>
          <textarea autoFocus className="input" aria-label={t('flow.condense.editLabel')} rows={10} value={edit} onChange={(e) => setEdit(e.target.value)} />
          <div className="condensed__actions">
            <button type="submit" className="btn btn--primary btn--sm" disabled={busy || !edit.trim() || disabled}>{t('flow.condense.save')}</button>
            <button type="button" className="btn btn--ghost btn--sm" onClick={() => setEdit(null)}>{t('common.action.cancel')}</button>
          </div>
        </form>
      ))}
    </aside>
  )
}

/** Above the message field while a part is being condensed, and when that failed. */
export function CondenseProgress({ run, onCancel, onRetry }: { run: CondenseRun; onCancel: () => void; onRetry: () => void }) {
  const t = useT()
  return (
    <section className="helper-card" aria-label={t('flow.condense.region')}>
      <div className="helper-card__head">
        <FoldVertical width={15} height={15} strokeWidth={1.75} aria-hidden className="helper-card__icon" />
        <span className="helper-card__title">{t('flow.condense.menu')}</span>
      </div>
      {run.error ? <ErrorNote onRetry={onRetry}>{run.error}</ErrorNote> : (
        // the newest lines: the text itself stands in the chat afterwards
        <div className="helper-card__text" ref={(el) => { if (el) el.scrollTop = el.scrollHeight }}>
          {run.text || <span className="helper-card__status" role="status"><Spinner size={13} /> {t('flow.condense.running')}</span>}
        </div>
      )}
      <div className="helper-card__actions">
        {run.running && <span className="summary-card__note">{t('flow.condense.after')}</span>}
        <button type="button" className="btn btn--secondary btn--xs" onClick={onCancel}>
          {run.running && <Square width={10} height={10} fill="currentColor" aria-hidden />}
          {t(run.running ? 'common.action.cancel' : 'common.action.close')}
        </button>
      </div>
    </section>
  )
}
