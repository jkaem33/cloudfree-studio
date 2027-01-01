import { useEffect, useRef, useState } from 'react'
import { ArrowUp, Check, ListPlus, Pencil, Play, X } from 'lucide-react'
import { attachmentsOf, changeQueued, dropQueued, editQueued, heldIn, queued, release, useQueueVersion, type Queued } from '../state/queue'
import { useT } from '../i18n'
import { IconButton, useAnnounce } from './ui'
import './chat-flow.css'

/**
 * Changes one waiting message, which does not go out meanwhile. What was written counts however the field goes away
 * (Enter, the pencil of another message, another chat), except after Escape.
 */
function QueueEdit({ chat, message, onDone }: { chat: string; message: Queued; onDone: () => void }) {
  const t = useT()
  const { id } = message
  const [text, setText] = useState(message.text)
  const field = useRef<HTMLTextAreaElement>(null)
  const written = useRef('')
  useEffect(() => {
    editQueued(id, true)
    field.current?.setSelectionRange(field.current.value.length, field.current.value.length)
    return () => {
      if (written.current.trim()) changeQueued(chat, id, written.current.trim())
      editQueued(id, false)
    }
  }, [chat, id])
  return (
    <form className="flow-queue__edit" onSubmit={(e) => { e.preventDefault(); onDone() }}>
      <textarea ref={field} autoFocus aria-label={t('flow.queue.editLabel')} value={text} rows={Math.min(6, text.split('\n').length + 1)}
        onChange={(e) => { setText(e.target.value); written.current = e.target.value }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault()
            e.stopPropagation()
            written.current = ''
            onDone()
          } else if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            onDone()
          }
        }} />
      <IconButton label={t('flow.queue.save')} size="sm" onClick={onDone}><Check width={15} height={15} aria-hidden /></IconButton>
    </form>
  )
}

/** Above the message field: what goes out after the running answer. */
export function ChatQueue({ chat, busy, onNow, onRemoved }: { chat: string; /** An answer is being written here. */ busy: boolean; onNow: (id: string) => void; onRemoved: () => void }) {
  const t = useT()
  const announce = useAnnounce()
  useQueueVersion()
  const [edit, setEdit] = useState<string | null>(null)
  const list = queued(chat)
  const held = heldIn(chat)
  if (!list.length) return null
  const toField = () => requestAnimationFrame(() => document.getElementById('composer-input')?.focus())
  return (
    <section className="flow-queue" aria-label={t('flow.queue.title')}>
      <p className="flow-queue__head">
        <ListPlus width={14} height={14} strokeWidth={1.75} aria-hidden />
        <span>{held ? (held.why === 'refused' ? t('flow.queue.held.refused', { error: held.error }) : t(`flow.queue.held.${held.why}`)) : t('flow.queue.note', { count: list.length })}</span>
        {held && !busy && (
          <button type="button" className="btn btn--secondary btn--xs" onClick={() => release(chat)}>
            <Play width={12} height={12} aria-hidden />
            {t('flow.queue.resume')}
          </button>
        )}
      </p>
      <ol className="flow-queue__list">
        {list.map((q) => (
          <li key={q.id} className="flow-queue__item">
            {edit === q.id ? <QueueEdit chat={chat} message={q} onDone={() => { setEdit(null); toField() }} /> : (
              <>
                <span className="flow-queue__text">
                  {q.text || attachmentsOf(q)}
                  {q.text && attachmentsOf(q) && <span className="flow-queue__more"> {attachmentsOf(q)}</span>}
                </span>
                {/* an answer in another chat is not stopped from here */}
                {(busy || held) && (
                  <button type="button" className="btn btn--ghost btn--xs" title={t('flow.queue.nowTitle')} onClick={() => { onNow(q.id); toField() }}>
                    <ArrowUp width={13} height={13} strokeWidth={2} aria-hidden />
                    {t('flow.queue.now')}
                  </button>
                )}
                <IconButton label={t('flow.queue.edit')} size="sm" onClick={() => setEdit(q.id)}>
                  <Pencil width={14} height={14} strokeWidth={1.75} aria-hidden />
                </IconButton>
                <IconButton label={t('flow.queue.remove')} size="sm" onClick={() => { dropQueued(chat, q.id); announce(t('flow.queue.removed')); onRemoved(); toField() }}>
                  <X width={14} height={14} strokeWidth={1.75} aria-hidden />
                </IconButton>
              </>
            )}
          </li>
        ))}
      </ol>
    </section>
  )
}
