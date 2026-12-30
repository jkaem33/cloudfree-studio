import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { BookmarkX, X } from 'lucide-react'
import { chatViewApi, type Bookmark } from '../api/chatView'
import { useChatAction } from '../lib/chatView'
import { focusChatMessage } from '../lib/chatSearch'
import { chatDate } from '../lib/format'
import { setBookmark, useBookmarkVersion } from '../state/chatShelf'
import { errorText } from '../state/studio'
import { useT } from '../i18n'
import { ErrorNote, IconButton, Spinner, useToast, useToastHost } from './ui'
import './chats.css'

/** All bookmarked answers. Lives next to the palette, because it opens from the sidebar, the palette and an answer. */
export function BookmarksDialog({ onOpenChat }: { onOpenChat: (id: string) => void }) {
  const [open, setOpen] = useState(false)
  useChatAction((action) => {
    if (action.do === 'bookmarks') setOpen(true)
  })
  return open ? <Bookmarks onClose={() => setOpen(false)} onOpenChat={onOpenChat} /> : null
}

function Bookmarks({ onClose, onOpenChat }: { onClose: () => void; onOpenChat: (id: string) => void }) {
  const t = useT()
  const toast = useToast()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref)
  const titleId = useId()
  const [list, setList] = useState<Bookmark[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const version = useBookmarkVersion()

  const load = useCallback(async () => {
    setError(null)
    try {
      setList(await chatViewApi.bookmarks())
    } catch (err) {
      setError(errorText(err))
    }
  }, [])
  useEffect(() => void load(), [load, version])
  // closed before it leaves the page: only then the focus goes back to where it was opened
  useLayoutEffect(() => {
    const d = ref.current
    if (d && !d.open) d.showModal()
    return () => d?.close()
  }, [])

  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const shown = (list ?? []).filter((b) => {
    const text = `${b.title} ${b.question} ${b.preview}`.toLowerCase()
    return words.every((w) => text.includes(w))
  })

  const go = (b: Bookmark) => {
    onClose()
    onOpenChat(b.chat_id)
    focusChatMessage({ chatId: b.chat_id, messageId: b.message_id, terms: [] })
  }
  const remove = async (b: Bookmark, index: number) => {
    setList((all) => all?.filter((x) => x.message_id !== b.message_id) ?? null)
    requestAnimationFrame(() => {
      const rows = ref.current?.querySelectorAll<HTMLElement>('.bm-open')
      ;(rows?.[Math.min(index, rows.length - 1)] ?? ref.current?.querySelector<HTMLElement>('[data-act="close"]'))?.focus()
    })
    try {
      await setBookmark(b.chat_id, b.message_id, false)
      toast(t('chatView.bookmark.removed'), 'neutral', { label: t('chatView.bookmarks.back'), onClick: () => void setBookmark(b.chat_id, b.message_id, true).catch(() => {}) })
    } catch (err) {
      void load()
      toast(t('chatView.bookmark.failed', { error: errorText(err) }), 'error')
    }
  }

  return (
    <dialog ref={ref} className="confirm bt-dialog cs-dialog dc-dialog" aria-labelledby={titleId}
      onCancel={(e) => { e.preventDefault(); onClose() }}
      onKeyDown={(e) => { if (e.key === 'Escape') e.stopPropagation() }}
      onClick={(e) => { if (e.target === ref.current) onClose() }}>
      <div className="bt">
        <header className="bt__head">
          <h2 id={titleId} className="confirm__title dc-title">{t('chatView.bookmarks.title')}</h2>
          <IconButton label={t('common.action.close')} size="sm" data-act="close" onClick={onClose}>
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        <div className="bt__body cs-body">
          {error && <ErrorNote onRetry={load}>{error}</ErrorNote>}
          {!list && !error && <p className="cs-loading"><Spinner size={14} /> {t('common.state.loading')}</p>}
          {list && <p className="cs-intro">{list.length ? t('chatView.bookmarks.intro') : t('chatView.bookmarks.empty')}</p>}
          {!!list && (list.length > 6 || !!query) && (
            <input className="input bm-search" type="search" value={query} onChange={(e) => setQuery(e.target.value)}
              aria-label={t('chatView.bookmarks.search')} placeholder={t('chatView.bookmarks.search')} autoComplete="off" spellCheck={false} />
          )}
          {!!list?.length && !shown.length && <p className="cs-intro" role="status">{t('chatView.bookmarks.nothing')}</p>}
          <ul className="cs-list">
            {shown.map((b, i) => (
              <li key={b.message_id} className="cs-row">
                <div className="cs-row__main">
                  <button type="button" className="link-btn dc-open bm-open" onClick={() => go(b)}>{b.question || b.title}</button>
                  <p className="cs-row__text bm-text">{b.preview}</p>
                  <p className="cs-row__text">{[b.title, chatDate(b.bookmarked_at), b.archived && t('chatView.bookmarks.archived')].filter(Boolean).join(' · ')}</p>
                </div>
                <div className="cs-row__actions">
                  <IconButton label={t('chatView.bookmarks.remove', { title: b.title })} size="sm" onClick={() => void remove(b, i)}>
                    <BookmarkX width={15} height={15} strokeWidth={1.75} aria-hidden />
                  </IconButton>
                </div>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </dialog>
  )
}
