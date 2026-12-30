/** What the chat surface adds to the chat list in the sidebar. */
import { Archive, Bookmark, Columns2, Ellipsis, FolderInput, Trash2 } from 'lucide-react'
import type { ChatSummary } from '../api/types'
import { chatAction } from '../lib/chatView'
import { useT } from '../i18n'
import { importOffered, importOpen } from '../lib/chatImport'
import { useStudio } from '../state/studio'
import { ArchiveItem, useArchive } from './Archive'
import { MenuButton } from './ChatExtras'
import { PHONE_QUERY, useMediaQuery } from './ui'
import './chat-surface.css'

/** An answer finished here while something else was open. */
export function UnseenDot() {
  const t = useT()
  return <span className="chat-item__new"><span className="sr-only">, {t('chatView.unseen.dot')}</span></span>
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

/** Beside the search field: the places a person needs now and then, in one menu. */
export function MoreChats({ archived, onArchive, onDeleted }: { archived: number; onArchive: () => void; onDeleted: () => void }) {
  const t = useT()
  const offered = importOffered(useStudio().status)
  const icon = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const
  return (
    <MenuButton
      label={t('shell.sidebar.moreChats')}
      className="icon-btn side-tools__more"
      items={[
        { key: 'bookmarks', label: t('chatView.menu.bookmarks'), icon: <Bookmark {...icon} />, onSelect: () => chatAction({ do: 'bookmarks' }) },
        { key: 'archive', label: archived ? t('chatView.archive.count', { n: archived }) : t('chatView.archive.title'), icon: <Archive {...icon} />, onSelect: onArchive },
        { key: 'deleted', label: t('chatTools.deleted.open'), icon: <Trash2 {...icon} />, onSelect: onDeleted },
        ...(offered ? [{ key: 'import', separated: true, label: t('share.import.entry'), hint: t('share.import.entryHint'), icon: <FolderInput {...icon} />, onSelect: () => importOpen.set(true) }] : []),
      ]}
    >
      <Ellipsis width={16} height={16} aria-hidden />
    </MenuButton>
  )
}
