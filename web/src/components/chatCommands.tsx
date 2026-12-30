import { Bookmark, Columns2, Eye, ListTree, Search } from 'lucide-react'
import { VIEW_MODES, chatAction, setViewMode } from '../lib/chatView'
import { t } from '../i18n'
import type { Cmd } from './Controls'
import { Keys } from './ShortcutKeys'
import type { ShortcutId } from '../lib/shortcuts'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const
const VIEW_NAMES = { answers: 'chatView.view.answers', normal: 'chatView.view.normal', details: 'chatView.view.details' } as const

/** Commands of the palette for the open chat; the bookmarks are always there. */
export function chatCommands({ chat, phone }: { chat: boolean; phone: boolean }): Cmd[] {
  const keys = (id: ShortcutId) => <span className="palette__keys" aria-hidden><Keys id={id} /></span>
  // the palette is closed first: the search takes the focus afterwards
  const later = (run: () => void) => () => requestAnimationFrame(run)
  const bookmarks: Cmd = {
    id: 'lesezeichen', group: 'aktionen', icon: <Bookmark {...ICON} />, label: t('chatView.menu.bookmarks'), text: t('chatView.bookmarks.words'),
    run: later(() => chatAction({ do: 'bookmarks' })),
  }
  // the settings and the images cover the chat: its commands would do nothing one can see
  if (!document.querySelector('main.chat:not([hidden])')) return [bookmarks]
  return [
    ...(chat ? [
      { id: 'im-chat-suchen', group: 'aktionen', icon: <Search {...ICON} />, label: t('chatView.menu.find'), text: t('chatView.words.find'), hint: keys('chat.find'), run: later(() => chatAction({ do: 'find' })) },
      { id: 'fragen', group: 'aktionen', icon: <ListTree {...ICON} />, label: t('chatView.menu.outline'), text: t('chatView.words.outline'), hint: keys('chat.outline'), run: later(() => chatAction({ do: 'outline' })) },
    ] satisfies Cmd[] : []),
    ...(phone ? [] : [
      { id: 'chat-daneben', group: 'aktionen', icon: <Columns2 {...ICON} />, label: t('chatView.menu.beside'), text: t('chatView.words.beside'), run: later(() => chatAction({ do: 'choose-beside' })) },
    ] satisfies Cmd[]),
    bookmarks,
    ...VIEW_MODES.map((view): Cmd => ({
      id: `ansicht-${view}`, group: 'aktionen', icon: <Eye {...ICON} />, label: t('chatView.view.now', { view: t(VIEW_NAMES[view]) }), text: t('chatView.words.view'),
      run: () => setViewMode(view),
    })),
  ]
}
