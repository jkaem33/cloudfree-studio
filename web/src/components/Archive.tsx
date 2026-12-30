import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { Archive, ArchiveRestore, ChevronRight } from 'lucide-react'
import { chatViewApi } from '../api/chatView'
import { setArchived } from '../state/chatShelf'
import { errorText } from '../state/studio'
import { useT } from '../i18n'
import { ErrorNote, Spinner, cx, useToast, useToastHost } from './ui'

const DAYS = [30, 90, 180, 365] as const

/** Archive a chat or bring it back; says what happened and takes it back on request. */
export function useArchive() {
  const t = useT()
  const toast = useToast()
  const change = async (id: string, on: boolean) => {
    try {
      await setArchived(id, on)
      if (on) toast(t('chatView.archive.done'), 'neutral', { label: t('common.action.undo'), onClick: () => void change(id, false) })
      else toast(t('chatView.archive.undone'))
    } catch (err) {
      toast(t('chatView.archive.failed', { error: errorText(err) }), 'error')
    }
  }
  return change
}

/** End of the chat list: opens the archived chats below it, and archives many old ones at once. */
export function ArchiveHead({ count, open, onToggle, onChanged }: { count: number; open: boolean; onToggle: () => void; onChanged: () => void }) {
  const t = useT()
  const [asking, setAsking] = useState(false)
  return (
    <>
      <button type="button" className="nav-item archive-head" aria-expanded={open} onClick={onToggle}>
        <Archive width={16} height={16} strokeWidth={1.75} aria-hidden />
        <span>{count ? t('chatView.archive.count', { n: count }) : t('chatView.archive.title')}</span>
        <ChevronRight className={cx('archive-head__chev', open && 'is-open')} width={14} height={14} strokeWidth={1.75} aria-hidden />
      </button>
      {open && !count && <p className="sidebar__empty">{t('chatView.archive.empty')}</p>}
      {open && (
        <button type="button" className="link-btn archive-older" onClick={() => setAsking(true)}>{t('chatView.archive.older')}</button>
      )}
      {asking && <ArchiveOlder onClose={() => setAsking(false)} onChanged={onChanged} />}
    </>
  )
}

function ArchiveOlder({ onClose, onChanged }: { onClose: () => void; onChanged: () => void }) {
  const t = useT()
  const toast = useToast()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref)
  const titleId = useId()
  const [days, setDays] = useState<number>(90)
  const [count, setCount] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // closed before it leaves the page: only then the focus goes back to where it was opened
  useLayoutEffect(() => {
    const d = ref.current
    if (d && !d.open) d.showModal()
    return () => d?.close()
  }, [])
  // how many it would be, before anything happens
  useEffect(() => {
    let live = true
    setCount(null)
    setError(null)
    chatViewApi.archiveOlder(days, true)
      .then((r) => live && setCount(r.count))
      .catch((err) => live && setError(errorText(err)))
    return () => { live = false }
  }, [days])

  const run = async () => {
    setBusy(true)
    try {
      const { ids } = await chatViewApi.archiveOlder(days, false)
      onClose()
      onChanged()
      toast(t('chatView.archive.olderDone', { count: ids.length }), 'neutral', {
        label: t('common.action.undo'),
        onClick: () => void chatViewApi.archiveMany(ids, false).then(onChanged, (err) => toast(t('chatView.archive.failed', { error: errorText(err) }), 'error')),
      })
    } catch (err) {
      setError(errorText(err))
      setBusy(false)
    }
  }
  return (
    <dialog ref={ref} className="confirm" aria-labelledby={titleId}
      onCancel={(e) => { e.preventDefault(); onClose() }}
      onKeyDown={(e) => { if (e.key === 'Escape') e.stopPropagation() }}
      onClick={(e) => { if (e.target === ref.current) onClose() }}>
      <div className="confirm__box">
        <h2 id={titleId} className="confirm__title">{t('chatView.archive.olderTitle')}</h2>
        <div className="confirm__text">
          <p>{t('chatView.archive.olderIntro')}</p>
          <label className="archive-days">
            <span>{t('chatView.archive.olderThan')}</span>
            <select className="input" value={days} autoFocus onChange={(e) => setDays(Number(e.target.value))}>
              {DAYS.map((d) => <option key={d} value={d}>{t('chatView.archive.days', { count: d })}</option>)}
            </select>
          </label>
          <p role="status">{count === null ? (error ? '' : t('common.state.loading')) : t('chatView.archive.olderCount', { count })}</p>
        </div>
        {error && <ErrorNote>{error}</ErrorNote>}
        <div className="confirm__actions">
          <button type="button" className="btn btn--secondary" onClick={onClose}>{t('common.action.cancel')}</button>
          <button type="button" className="btn btn--primary" disabled={busy || !count} onClick={() => void run()}>
            {busy && <Spinner size={14} />}
            {t('chatView.archive.olderConfirm')}
          </button>
        </div>
      </div>
    </dialog>
  )
}

/** Above the message field of an archived chat. */
export function ArchivedNote({ chat }: { chat: string }) {
  const t = useT()
  const change = useArchive()
  return (
    <p className="composer-info">
      <Archive width={14} height={14} strokeWidth={1.75} aria-hidden />
      <span>{t('chatView.archive.note')} </span>
      <button type="button" className="link-btn" onClick={() => void change(chat, false)}>{t('chatView.archive.bringBack')}</button>
    </p>
  )
}

/** The line in the menu of a chat (sidebar). */
export function ArchiveItem({ archived, onSelect }: { archived: boolean; onSelect: () => void }) {
  const t = useT()
  const Icon = archived ? ArchiveRestore : Archive
  return (
    <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={onSelect}>
      <Icon width={15} height={15} strokeWidth={1.75} aria-hidden /> {t(archived ? 'chatView.menu.unarchive' : 'chatView.menu.archive')}
    </button>
  )
}
