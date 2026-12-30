import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowUp, MessageCircleQuestion, Quote, Square, SquarePen, TextCursorInput, X } from 'lucide-react'
import type { AsideApi } from '../state/aside'
import { useT } from '../i18n'
import { Markdown } from './Markdown'
import { ErrorNote, IconButton, Spinner } from './ui'
import './chat-flow.css'

/** Docked above the message field: ask something in between. Nothing of it is kept in the chat. */
export function SideQuestion({ aside, onOwnChat, onToField, seq }: {
  aside: AsideApi
  /** A chat of its own, with this as a quote. */
  onOwnChat: (question: string, answer: string) => void
  onToField: (answer: string) => void
  /** Counts up when it is opened (again): the field takes the focus. */
  seq: number
}) {
  const t = useT()
  const [text, setText] = useState('')
  const field = useRef<HTMLTextAreaElement>(null)
  const body = useRef<HTMLDivElement>(null)
  const open = aside.open
  const last = open?.turns.at(-1)
  useEffect(() => {
    if (seq) field.current?.focus()
  }, [seq])
  // follow the answer, unless somebody reads further up
  const atEnd = useRef(true)
  useLayoutEffect(() => {
    const el = body.current
    if (!el || !atEnd.current) return
    el.scrollTop = el.scrollHeight
    // in a low window the card is taller than its place: its end stays in view
    field.current?.scrollIntoView?.({ block: 'nearest' })
  }, [last?.answer, last?.state, open?.turns.length])
  useLayoutEffect(() => {
    const el = field.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 140)}px`
  }, [text])
  if (!open) return null
  const close = () => {
    aside.close()
    setText('')
    requestAnimationFrame(() => document.getElementById('composer-input')?.focus())
  }
  const ask = () => {
    if (!text.trim() || aside.busy) return
    atEnd.current = true
    aside.ask(text.trim())
    setText('')
  }
  return (
    <section className="helper-card aside" aria-label={t('flow.aside.title')}
      onKeyDown={(e) => {
        if (e.key !== 'Escape' || e.defaultPrevented) return
        e.preventDefault()
        e.stopPropagation()
        if (aside.busy) aside.stop()
        else close()
      }}>
      <div className="helper-card__head">
        <MessageCircleQuestion width={15} height={15} strokeWidth={1.75} aria-hidden className="helper-card__icon" />
        <h2 className="helper-card__title">{t('flow.aside.title')}</h2>
        <span className="helper-card__idea">{t('flow.aside.note')}</span>
        <IconButton label={t('flow.aside.close')} size="sm" className="helper-card__close" onClick={close}>
          <X width={15} height={15} aria-hidden />
        </IconButton>
      </div>
      {!!open.turns.length && (
        <div className="aside__turns" ref={body} tabIndex={0} role="group" aria-label={t('flow.aside.title')}
          onScroll={(e) => { const el = e.currentTarget; atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24 }}>
          {open.turns.map((turn, i) => (
            <div key={i} className="aside__turn">
              {turn.quote && <blockquote className="aside__quote">{turn.quote}</blockquote>}
              <p className="aside__question">{turn.question}</p>
              {turn.answer && <Markdown answer text={turn.answer} streaming={turn.state === 'running'} />}
              {turn.state === 'waiting' && <p className="helper-card__status" role="status"><Spinner size={13} /> {t('flow.aside.waiting')}</p>}
              {turn.state === 'running' && !turn.answer && <p className="helper-card__status" role="status"><Spinner size={13} /> {t('flow.aside.thinking')}</p>}
              {turn.state === 'failed' && <ErrorNote>{t('flow.aside.failed', { error: turn.error ?? '' })}</ErrorNote>}
            </div>
          ))}
        </div>
      )}
      {last?.state === 'done' && last.answer && (
        <div className="helper-card__actions aside__actions">
          <button type="button" className="btn btn--ghost btn--xs" onClick={() => onOwnChat(last.question, last.answer)}>
            <SquarePen width={13} height={13} strokeWidth={1.75} aria-hidden />
            {t('flow.aside.ownChat')}
          </button>
          <button type="button" className="btn btn--ghost btn--xs" onClick={() => onToField(last.answer)}>
            <TextCursorInput width={13} height={13} strokeWidth={1.75} aria-hidden />
            {t('flow.aside.toField')}
          </button>
        </div>
      )}
      {open.quote && (
        <div className="aside__about">
          <Quote width={13} height={13} strokeWidth={1.75} aria-hidden />
          <span className="sr-only">{t('flow.aside.about')}: </span>
          <span className="aside__about-text">{open.quote}</span>
          <IconButton label={t('flow.aside.dropQuote')} size="sm" onClick={() => { aside.dropQuote(); field.current?.focus() }}>
            <X width={13} height={13} aria-hidden />
          </IconButton>
        </div>
      )}
      <form className="aside__form" onSubmit={(e) => { e.preventDefault(); ask() }}>
        <textarea ref={field} rows={1} maxLength={4000} aria-label={t('flow.aside.label')} placeholder={t('flow.aside.placeholder')} value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
            e.preventDefault()
            ask()
          }} />
        {aside.busy ? (
          <button type="button" className="send send--stop send--sm" aria-label={t('flow.aside.stop')} title={t('flow.aside.stop')} onClick={aside.stop}>
            <Square width={11} height={11} fill="currentColor" aria-hidden />
          </button>
        ) : (
          <button type="submit" className="send send--sm" aria-label={t('flow.aside.send')} title={t('flow.aside.send')} disabled={!text.trim()}>
            <ArrowUp width={15} height={15} strokeWidth={2.25} aria-hidden />
          </button>
        )}
      </form>
    </section>
  )
}
