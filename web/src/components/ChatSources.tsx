import { useCallback, useRef, useState } from 'react'
import { MessageSquare, X } from 'lucide-react'
import type { ChatSource, SourceChat } from '../api/sources'
import { keptFiles, useKeepFiles } from '../lib/attachments'
import { chatDate } from '../lib/format'
import { useT } from '../i18n'
import { IconButton, cx } from './ui'
import './sources.css'

/** So many earlier chats go along with a question (the same number as MAX_CHAT_SOURCES in chat_sources.py). */
export const CHATS_MAX = 3

interface Draft {
  /** Name of the unsent message it belongs to (`chatDraft`). */
  chat: string
  value: SourceChat
  /** Sent with the message that is being answered: hidden until that is through. */
  sending?: boolean
}

/** Earlier chats chosen with @ for the unsent message of `chat`; kept with its text like documents. */
export function useChatSources(chat: string) {
  const [drafts, setDrafts] = useState<Draft[]>(() => keptFiles<SourceChat>('chats'))
  useKeepFiles('chats', drafts.filter((d) => !d.sending))
  const ref = useRef(drafts)
  ref.current = drafts
  const chosen = drafts.filter((d) => d.chat === chat && !d.sending).map((d) => d.value)

  /** false: there are as many as fit already. */
  const add = useCallback((value: SourceChat): boolean => {
    const there = ref.current.filter((d) => d.chat === chat && !d.sending)
    if (there.some((d) => d.value.id === value.id)) return true
    if (there.length >= CHATS_MAX) return false
    setDrafts((all) => [...all, { chat, value }])
    return true
  }, [chat])
  const remove = useCallback((id: string) => setDrafts((all) => all.filter((d) => d.chat !== chat || d.value.id !== id || d.sending)), [chat])
  /** Sending, as with documents: they leave the field at once; `done(false)` brings them back. */
  const take = useCallback(() => {
    const sent = new Set(ref.current.filter((d) => d.chat === chat && !d.sending).map((d) => d.value))
    setDrafts((all) => all.map((d) => (sent.has(d.value) ? { ...d, sending: true } : d)))
    return (ok: boolean) =>
      setDrafts((all) => (ok ? all.filter((d) => !sent.has(d.value)) : all.map((d) => (sent.has(d.value) ? { ...d, sending: false } : d))))
  }, [chat])
  const move = useCallback((from: string, to: string) => setDrafts((all) => all.map((d) => (d.chat === from ? { ...d, chat: to } : d))), [])

  return { chosen, add, remove, take, move }
}

/** The chosen chats above the message field. */
export function ComposerChats({ chats, onRemove }: { chats: SourceChat[]; onRemove: (id: string) => void }) {
  const t = useT()
  if (!chats.length) return null
  return (
    <ul className="composer__docs" aria-label={t('sources.chats.attached')}>
      {chats.map((c) => (
        <li key={c.id} className="doc-chip">
          <span className="doc-chip__icon" aria-hidden><MessageSquare width={15} height={15} strokeWidth={1.75} /></span>
          <span className="doc-chip__text">
            <span className="doc-chip__name" title={c.title}>{c.title}</span>
            <span className="doc-chip__meta">{t('sources.chats.meta', { date: chatDate(c.updated_at) })}</span>
          </span>
          <IconButton label={t('sources.chats.remove', { title: c.title })} size="sm" className="doc-chip__remove" onClick={() => onRemove(c.id)}>
            <X width={14} height={14} aria-hidden />
          </IconButton>
        </li>
      ))}
    </ul>
  )
}

/** Earlier chats an own message came with; a click opens one. */
export function MessageChats({ chats, onOpen }: { chats: ChatSource[]; onOpen: (id: string) => void }) {
  const t = useT()
  return (
    <div className="msg-docs">
      {chats.map((c) => (
        <button key={c.id} type="button" className="msg-doc" onClick={() => onOpen(c.id)} title={t('sources.chats.open')}>
          <span className="msg-doc__icon" aria-hidden><MessageSquare width={16} height={16} strokeWidth={1.75} /></span>
          <span className="msg-doc__text">
            <span className="msg-doc__name">{c.title}</span>
            <span className={cx('msg-doc__meta', c.truncated && 'is-cut')}>
              {t('sources.chats.meta', { date: chatDate(c.date) })}
              {c.truncated && <span title={t('sources.chats.cutWhy')}> · {t('sources.chats.cut')}</span>}
            </span>
          </span>
        </button>
      ))}
    </div>
  )
}
