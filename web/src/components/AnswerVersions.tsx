import { Check, ChevronLeft, ChevronRight, Copy, Undo2 } from 'lucide-react'
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import type { InterruptedEdit as Edit } from '../api/types'
import { useT } from '../i18n'
import { copyOf } from '../lib/copyAnswer'
import { errorText } from '../state/studio'
import { scrollArea } from './ChatExtras'
import { Markdown } from './Markdown'
import { copyText, cx, useAnnounce, useCopyAllowed, useToast } from './ui'

/** "‹ 2 of 3 ›": page through the versions of an answer or of a question. */
export function Pager({ label, at, count, onGo, disabled }: {
  label: string
  /** The one that is shown, from 0. */
  at: number
  count: number
  onGo: (to: number, step: -1 | 1) => void
  disabled?: boolean
}) {
  const t = useT()
  const announce = useAnnounce()
  const button = (step: -1 | 1) => {
    const to = at + step
    const off = disabled || to < 0 || to >= count
    return (
      <button
        type="button"
        className="pager__btn"
        data-step={step}
        // no `disabled`: at either end the focus would be lost
        aria-disabled={off || undefined}
        aria-label={t(step < 0 ? 'chatMore.pager.back' : 'chatMore.pager.forward')}
        title={t(step < 0 ? 'chatMore.pager.back' : 'chatMore.pager.forward')}
        onClick={() => {
          if (off) return
          onGo(to, step)
          announce(t('chatMore.pager.of', { n: to + 1, count }))
        }}
      >
        {step < 0 ? <ChevronLeft width={15} height={15} strokeWidth={1.75} aria-hidden /> : <ChevronRight width={15} height={15} strokeWidth={1.75} aria-hidden />}
      </button>
    )
  }
  return (
    <span className="pager" role="group" aria-label={label}>
      {button(-1)}
      <span className="pager__at">{t('chatMore.pager.of', { n: at + 1, count })}</span>
      {button(1)}
    </span>
  )
}

/** Paging through the earlier answers in the place of the answer in the chat, which is the last page. Only a look:
 *  the chat goes on with the one it has. */
export function useEarlierAnswer(answer: { id?: string }, versions: string[] | undefined, newest: boolean, disabled: boolean) {
  const t = useT()
  const turn = useRef<HTMLDivElement>(null)
  const count = versions?.length ?? 0
  // another answer in this place, or a message after it: back to what the chat has
  const place = `${answer.id} ${count} ${newest}`
  const [look, setLook] = useState<{ n: number; place: string } | null>(null)
  const shown = look?.place === place ? look.n : null
  /** The arrow that was used stays under the pointer and keeps the focus, however long the other answer is. */
  const used = useRef<{ step: number; top: number } | null>(null)
  useLayoutEffect(() => {
    const last = used.current
    used.current = null
    const arrow = last && turn.current?.querySelector<HTMLElement>(`.pager [data-step="${last.step}"]`)
    if (!arrow) return
    scrollArea(arrow).scrollTop += arrow.getBoundingClientRect().top - last.top
    arrow.focus({ preventScroll: true })
  }, [shown])
  const pager: ReactNode = count > 0 && (
    <Pager
      label={t('chatMore.versions.label')}
      at={shown ?? count}
      count={count + 1}
      disabled={disabled}
      onGo={(to, step) => {
        const arrow = turn.current?.querySelector(`.pager [data-step="${step}"]`)
        used.current = arrow ? { step, top: arrow.getBoundingClientRect().top } : null
        setLook(to < count ? { n: to, place } : null)
      }}
    />
  )
  return { turn, pager, shown }
}

/** An earlier answer in the place of the one in the chat. */
export function EarlierAnswer({ text, pager, last, minHeight, onUse, swaps, disabled }: {
  text: string
  /** The answer in the chat has text, so it becomes an earlier answer itself. */
  swaps: boolean
  pager: ReactNode
  last: boolean
  minHeight?: number
  onUse: () => Promise<void>
  disabled: boolean
}) {
  const t = useT()
  const mayCopy = useCopyAllowed()
  const announce = useAnnounce()
  const [copied, setCopied] = useState(false)
  return (
    <div className={cx('msg msg--ai msg--earlier', last && 'is-last')} style={minHeight ? { minHeight } : undefined}>
      <div className="msg__body">
        <h2 className="sr-only">{t('chatMore.versions.earlier')}</h2>
        <Markdown answer text={text} />
        <div className="msg__foot">
          {pager}
          <span className="pager__what">{t('chatMore.versions.earlier')}</span>
          <UseAnswer onUse={onUse} disabled={disabled} swaps={swaps} />
          {mayCopy && (
            <button
              type="button"
              className="msg__copy"
              onClick={async () => {
                const { text: plain, html } = copyOf(text)
                if (!(await copyText(plain, html))) return
                announce(t('chat.answer.copied'))
                setCopied(true)
                window.setTimeout(() => setCopied(false), 1600)
              }}
              aria-label={t('chatMore.versions.copy')}
              title={t('chatMore.versions.copy')}
            >
              {copied ? <Check width={15} height={15} aria-hidden /> : <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

function UseAnswer({ onUse, swaps, disabled }: { onUse: () => Promise<void>; swaps: boolean; disabled?: boolean }) {
  const t = useT()
  const toast = useToast()
  return (
    <button
      type="button"
      className="btn btn--secondary btn--xs"
      disabled={disabled}
      title={t('chatMore.versions.useTitle')}
      onClick={async () => {
        try {
          await onUse()
          toast(t(swaps ? 'chatMore.versions.used' : 'chatMore.versions.usedOnly'))
        } catch (err) {
          toast(t('chatMore.versions.failed', { error: errorText(err) }), 'error')
        }
      }}
    >
      <Undo2 width={13} height={13} strokeWidth={1.75} aria-hidden />
      {t('chatMore.versions.use')}
    </button>
  )
}

/** Earlier answers to a question that has no answer now: read, copy, or put one back into the chat. */
export function AnswerVersions({ versions, onUse, disabled }: {
  versions: string[]
  onUse: (index: number) => Promise<void>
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
            <UseAnswer onUse={() => onUse(n)} swaps={false} disabled={disabled} />
            {mayCopy && (
              <button
                type="button"
                className="btn btn--ghost btn--xs"
                aria-label={t('chatMore.versions.copy')}
                onClick={async () => {
                  const { text, html } = copyOf(answer)
                  if (await copyText(text, html)) toast(t('chat.answer.copied'))
                  else toast(t('chat.menu.copyFailed'), 'error')
                }}
              >
                <Copy width={13} height={13} strokeWidth={1.75} aria-hidden />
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
