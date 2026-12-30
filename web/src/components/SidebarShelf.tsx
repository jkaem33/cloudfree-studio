/** What the chat surface adds to the chat list in the sidebar. */
import { Bookmark, Columns2 } from 'lucide-react'
import type { ChatSummary } from '../api/types'
import { chatAction } from '../lib/chatView'
import { useT } from '../i18n'
import { ArchiveItem, useArchive } from './Archive'
import { PHONE_QUERY, useMediaQuery } from './ui'
import './chat-surface.css'

/** An answer finished here while something else was open. */
export function UnseenDot() {
  const t = useT()
  return <span className="chat-item__new"><span className="sr-only">{t('chatView.unseen.dot')}: </span></span>
}

/** Lines in the menu of a chat: open it beside the open one, archive it. */
export function ShelfItems({ chat, openId, onDone }: {
  chat: ChatSummary
  /** The chat in front; undefined while something else than the chat area is open. */
  openId: string | null | undefined
  /** `gone`: the row left its place in the list. */
  onDone: (gone: boolean) => void
}) {
  const t = useT()
  const phone = useMediaQuery(PHONE_QUERY)
  const archive = useArchive()
  return (
    <>
      {!phone && openId !== undefined && openId !== chat.id && (
        <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={() => { onDone(false); chatAction({ do: 'beside', id: chat.id }) }}>
          <Columns2 width={15} height={15} strokeWidth={1.75} aria-hidden /> {t('chatView.beside.open')}
        </button>
      )}
      {!chat.temporary && <ArchiveItem archived={!!chat.archived} onSelect={() => { onDone(true); void archive(chat.id, !chat.archived) }} />}
    </>
  )
}

export function BookmarksNav() {
  const t = useT()
  return (
    <button type="button" className="nav-item bookmarks-nav" onClick={() => chatAction({ do: 'bookmarks' })}>
      <Bookmark width={16} height={16} strokeWidth={1.75} aria-hidden />
      <span>{t('chatView.menu.bookmarks')}</span>
    </button>
  )
}
