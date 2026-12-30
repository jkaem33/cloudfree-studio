import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { ArrowLeft, RotateCcw, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { ChatMessage, DeletedChat } from '../api/types'
import { errorText } from '../state/studio'
import { chatDate } from '../lib/format'
import { useT } from '../i18n'
import { Markdown } from './Markdown'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, useToast, useToastHost } from './ui'
import './chats.css'

/** Deleted chats: read one, bring it back, or delete it for good. */
export function DeletedChats({ open, onClose, onRestored }: {
  open: boolean
  onClose: () => void
  /** The chat is back under this id. */
  onRestored: (id: string) => void
}) {
  const t = useT()
  const toast = useToast()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref, open)
  const titleId = useId()
  const [list, setList] = useState<DeletedChat[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reading, setReading] = useState<{ chat: DeletedChat; messages: ChatMessage[] | null } | null>(null)
  /** What the question before deleting for good is about: one chat or all of them. */
  const [purging, setPurging] = useState<DeletedChat | 'all' | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setError(null)
    try {
      setList(await api.deletedChats())
    } catch (err) {
      setError(errorText(err))
    }
  }, [])

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
    if (open) void load()
    else {
      setList(null)
      setReading(null)
    }
  }, [open, load])

  // the row or the page with the focus is gone: never let the focus fall to the page behind
  const focus = (selector: string) => requestAnimationFrame(() => (ref.current?.querySelector<HTMLElement>(selector) ?? ref.current?.querySelector<HTMLElement>('[data-act="close"]'))?.focus())
  const back = () => {
    const key = reading?.chat.key
    setReading(null)
    focus(`[data-key="${key}"] [data-act="read"]`)
  }

  const read = async (chat: DeletedChat) => {
    setReading({ chat, messages: null })
    setError(null)
    focus('[data-act="back"]')
    try {
      const { messages } = await api.deletedChat(chat.key)
      setReading((now) => (now?.chat.key === chat.key ? { chat, messages } : now))
    } catch (err) {
      setReading(null)
      setError(errorText(err))
    }
  }

  const restore = async (chat: DeletedChat) => {
    setBusy(true)
    setError(null)
    try {
      const { id } = await api.restoreChat(chat.key)
      toast(t('chatTools.deleted.restored'))
      onRestored(id)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const purge = async () => {
    if (!purging) return
    setBusy(true)
    setError(null)
    try {
      if (purging === 'all') await api.purgeAllChats()
      else await api.purgeChat(purging.key)
      const at = purging === 'all' ? -1 : (list ?? []).findIndex((c) => c.key === purging.key)
      const next = at < 0 ? null : (list?.[at + 1] ?? list?.[at - 1])
      setReading(null)
      await load()
      focus(`[data-key="${next?.key}"] [data-act="read"]`)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setPurging(null)
      setBusy(false)
    }
  }

  const actions = (chat: DeletedChat) => (
    <>
      {chat.readable && (
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => void restore(chat)}>
          <RotateCcw width={14} height={14} strokeWidth={1.75} aria-hidden />
          {t('chatTools.deleted.restore')}
        </button>
      )}
      <IconButton label={t('chatTools.deleted.purge', { title: chat.title })} size="sm" disabled={busy} onClick={() => setPurging(chat)}>
        <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
      </IconButton>
    </>
  )

  return (
    <dialog
      ref={ref}
      className="confirm bt-dialog cs-dialog dc-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        if (e.target !== ref.current) return
        e.preventDefault()
        if (reading) back()
        else onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      <div className="bt">
        <header className="bt__head">
          {reading && (
            <IconButton label={t('chatTools.deleted.back')} size="sm" data-act="back" onClick={back}>
              <ArrowLeft width={16} height={16} aria-hidden />
            </IconButton>
          )}
          <h2 id={titleId} className="confirm__title dc-title">
            {reading ? reading.chat.title : t('chatTools.deleted.title')}
          </h2>
          <IconButton label={t('common.action.close')} size="sm" data-act="close" onClick={onClose}>
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        <div className="bt__body cs-body" tabIndex={reading ? 0 : undefined} role={reading ? 'group' : undefined} aria-labelledby={reading ? titleId : undefined}>
          {error && <ErrorNote onRetry={list ? undefined : load}>{error}</ErrorNote>}
          {(reading ? !reading.messages : !list && !error) && (
            <p className="cs-loading">
              <Spinner size={14} /> {t('common.state.loading')}
            </p>
          )}
          {reading?.messages?.map((m, i) => (
            <section key={m.id ?? i} className="dc-message">
              <h3 className="dc-message__who">{m.role === 'user' ? t('chat.view.you') : t('chat.answer.heading')}</h3>
              {m.role === 'user' ? <p className="dc-message__own">{m.content}</p> : <Markdown answer text={m.content} />}
            </section>
          ))}
          {!reading && list && (
            <>
              <p className="cs-intro">{list.length ? t('chatTools.deleted.intro') : t('chatTools.deleted.empty')}</p>
              <ul className="cs-list">
                {list.map((chat) => (
                  <li key={chat.key} className="cs-row" data-key={chat.key}>
                    <div className="cs-row__main">
                      {chat.readable ? (
                        <button type="button" className="link-btn dc-open" data-act="read" onClick={() => void read(chat)}>
                          {chat.title}
                        </button>
                      ) : (
                        <span className="cs-row__name">{chat.title}</span>
                      )}
                      <p className="cs-row__text">
                        {chat.readable
                          ? [
                              chat.deleted_at && t('chatTools.deleted.when', { date: chatDate(chat.deleted_at) }),
                              t('chatTools.deleted.messages', { count: chat.message_count }),
                            ].filter(Boolean).join(' · ')
                          : t('chatTools.deleted.damaged')}
                      </p>
                    </div>
                    <div className="cs-row__actions">{actions(chat)}</div>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
        {(reading || !!list?.length) && (
          <footer className="bt__foot dc-foot">
            {reading ? (
              actions(reading.chat)
            ) : (
              <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => setPurging('all')}>
                <Trash2 width={14} height={14} strokeWidth={1.75} aria-hidden />
                {t('chatTools.deleted.purgeAll')}
              </button>
            )}
          </footer>
        )}
      </div>
      <ConfirmDialog
        open={!!purging}
        title={purging === 'all' ? t('chatTools.deleted.purgeAllTitle') : t('chatTools.deleted.purgeTitle')}
        confirmLabel={t('chatTools.deleted.purgeConfirm')}
        danger
        busy={busy}
        onCancel={() => setPurging(null)}
        onConfirm={() => void purge()}
      >
        {purging === 'all'
          ? t('chatTools.deleted.purgeAllBody', { count: list?.length ?? 0 })
          : t('chatTools.deleted.purgeBody', { title: purging?.title ?? '' })}
      </ConfirmDialog>
    </dialog>
  )
}
