import { useState } from 'react'
import { ArrowUp, Check, ListPlus, Pencil, Play, X } from 'lucide-react'
import { attachmentsOf, changeQueued, dropQueued, editQueued, heldIn, queued, release, useQueueVersion } from '../state/queue'
import { useT } from '../i18n'
import { IconButton, useAnnounce } from './ui'
import './chat-flow.css'

/** Above the message field: what goes out after the running answer. */
export function ChatQueue({ chat, busy, onNow }: { chat: string; /** An answer is being written here. */ busy: boolean; onNow: (id: string) => void }) {
  const t = useT()
  const announce = useAnnounce()
  useQueueVersion()
  const [edit, setEdit] = useState<{ id: string; text: string } | null>(null)
  const list = queued(chat)
  const held = heldIn(chat)
  if (!list.length) return null
  const toField = () => requestAnimationFrame(() => document.getElementById('composer-input')?.focus())
  const close = (save: boolean) => {
    if (!edit) return
    if (save && edit.text.trim()) changeQueued(chat, edit.id, edit.text.trim())
    editQueued(edit.id, false)
    setEdit(null)
    toField()
  }
  return (
    <section className="flow-queue" aria-label={t('flow.queue.title')}>
      <p className="flow-queue__head">
        <ListPlus width={14} height={14} strokeWidth={1.75} aria-hidden />
        <span>{held ? (held.why === 'refused' ? t('flow.queue.held.refused', { error: held.error }) : t(`flow.queue.held.${held.why}`)) : t('flow.queue.note')}</span>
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
            {edit?.id === q.id ? (
              <form className="flow-queue__edit" onSubmit={(e) => { e.preventDefault(); close(true) }}>
                <textarea autoFocus aria-label={t('flow.queue.editLabel')} value={edit.text} rows={Math.min(6, edit.text.split('\n').length + 1)}
                  onChange={(e) => setEdit({ ...edit, text: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      e.preventDefault()
                      e.stopPropagation()
                      close(false)
                    } else if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                      e.preventDefault()
                      close(true)
                    }
                  }} />
                <IconButton label={t('flow.queue.save')} size="sm" onClick={() => close(true)}><Check width={15} height={15} aria-hidden /></IconButton>
              </form>
            ) : (
              <>
                <span className="flow-queue__text">
                  {q.text || attachmentsOf(q)}
                  {q.text && attachmentsOf(q) && <span className="flow-queue__more"> {attachmentsOf(q)}</span>}
                </span>
                <button type="button" className="btn btn--ghost btn--xs" title={t('flow.queue.nowTitle')} onClick={() => { onNow(q.id); toField() }}>
                  <ArrowUp width={13} height={13} strokeWidth={2} aria-hidden />
                  {t('flow.queue.now')}
                </button>
                <IconButton label={t('flow.queue.edit')} size="sm" onClick={() => { editQueued(q.id, true); setEdit({ id: q.id, text: q.text }) }}>
                  <Pencil width={14} height={14} strokeWidth={1.75} aria-hidden />
                </IconButton>
                <IconButton label={t('flow.queue.remove')} size="sm" onClick={() => { dropQueued(chat, q.id); announce(t('flow.queue.removed')); toField() }}>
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
