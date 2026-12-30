import { Copy, Undo2 } from 'lucide-react'
import type { InterruptedEdit as Edit } from '../api/types'
import { useT } from '../i18n'
import { errorText } from '../state/studio'
import { Markdown } from './Markdown'
import { copyText, useCopyAllowed, useToast } from './ui'

/** Earlier answers to a question ("Regenerate", "Edit"): read, copy, or put one back into the chat. */
export function AnswerVersions({ versions, swaps, onUse, disabled }: {
  versions: string[]
  /** The answer in the chat has text, so it becomes a previous answer itself. */
  swaps: boolean
  onUse?: (index: number) => Promise<void>
  disabled?: boolean
}) {
  const t = useT()
  const toast = useToast()
  const mayCopy = useCopyAllowed()
  return (
    <details className="answer-history">
      <summary>{t('chatMore.versions.count', { count: versions.length })}</summary>
      {versions.map((answer, n) => (
        <section key={n} className="answer-history__item" aria-label={t('chatMore.versions.nth', { n: n + 1 })}>
          <Markdown answer text={answer} />
          <div className="answer-history__bar">
            {onUse && (
              <button
                type="button"
                className="btn btn--secondary btn--sm"
                disabled={disabled}
                onClick={async () => {
                  try {
                    await onUse(n)
                    toast(t(swaps ? 'chatMore.versions.used' : 'chatMore.versions.usedOnly'))
                  } catch (err) {
                    toast(t('chatMore.versions.failed', { error: errorText(err) }), 'error')
                  }
                }}
              >
                <Undo2 width={14} height={14} strokeWidth={1.75} aria-hidden />
                {t('chatMore.versions.use')}
              </button>
            )}
            {mayCopy && (
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                aria-label={t('chatMore.versions.copy')}
                onClick={async () => {
                  if (await copyText(answer)) toast(t('chat.answer.copied'))
                  else toast(t('chat.menu.copyFailed'), 'error')
                }}
              >
                <Copy width={14} height={14} strokeWidth={1.75} aria-hidden />
                {t('common.action.copy')}
              </button>
            )}
          </div>
        </section>
      ))}
    </details>
  )
}

/** What an "Edit" that broke off had: take the question over again, or discard both. */
export function InterruptedEdit({ edit, onUse, onDiscard, disabled }: {
  edit: Edit
  onUse: () => void
  onDiscard: () => Promise<void>
  disabled?: boolean
}) {
  const t = useT()
  const toast = useToast()
  return (
    <section className="answer-history" aria-label={t('chatMore.interruptedEdit.question')} data-interrupted-edit>
      <p>{t('chatMore.interruptedEdit.title')}</p>
      <div className="answer-history__item">
        <h3>{t('chatMore.interruptedEdit.question')}</h3>
        <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{edit.content}</p>
        {edit.answer && (
          <>
            <h3>{t('chatMore.interruptedEdit.answer')}</h3>
            <Markdown answer text={edit.answer} />
          </>
        )}
        <div className="answer-history__bar">
          <button type="button" className="btn btn--secondary btn--sm" disabled={disabled} onClick={onUse}>
            {t('chatMore.interruptedEdit.use')}
          </button>
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            disabled={disabled}
            onClick={() => onDiscard().catch((err) => toast(t('chatMore.interruptedEdit.failed', { error: errorText(err) }), 'error'))}
          >
            {t('chatMore.interruptedEdit.discard')}
          </button>
        </div>
      </div>
    </section>
  )
}
