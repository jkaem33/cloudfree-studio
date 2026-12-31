import {
  Archive, AtSign, BookOpen, Bookmark, Columns2, Copy, Eye, FileSearch, FileText, FoldVertical, History, ImagePlus, ListTree, MessageCircleQuestion, Mic, NotebookPen,
  Paperclip, Pin, Printer, ScrollText, Search, Sparkles, UserRound, UsersRound, Volume2, WandSparkles, type LucideIcon,
} from 'lucide-react'
import { VIEW_MODES, chatAction, setViewMode, type ChatAction } from '../lib/chatView'
import { offered } from '../lib/offers'
import type { ShortcutId } from '../lib/shortcuts'
import { t } from '../i18n'
import type { Cmd } from './paletteCommands'
import { Keys } from './ShortcutKeys'
import { copyAllowed } from './ui'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const
const VIEW_NAMES = { answers: 'chatView.view.answers', normal: 'chatView.view.normal', details: 'chatView.view.details' } as const

interface Options {
  phone: boolean
  /** Pictures can be made on this computer. */
  pictures: boolean
  /** Brings the chat, or the images, on the screen, then runs. */
  inChat: (run: () => void) => () => void
  inImages: (run: () => void) => () => void
}

/** The palette for the chat: what its menus offer, by the same names. */
export function chatCommands({ phone, pictures, inChat, inImages }: Options): Cmd[] {
  const keys = (id: ShortcutId) => <span className="palette__keys" aria-hidden><Keys id={id} /></span>
  const act = (id: string, Icon: LucideIcon, label: string, action: ChatAction): Cmd => ({
    id, group: 'aktionen', icon: <Icon {...ICON} />, label, run: inChat(() => chatAction(action)),
  })
  /** `always`: not there means that this computer does not have it; the others wait for a chat with an answer. */
  const entry = (id: string, key: string, Icon: LucideIcon, label: string, more: { always?: boolean; hint?: Cmd['hint'] } = {}): Cmd[] => {
    const now = offered('chat', key)
    if (!now && more.always) return []
    return [{
      id, group: 'aktionen', icon: <Icon {...ICON} />, label, hint: more.hint,
      disabled: now && !now.disabled ? null : t('find.needsChat'),
      run: inChat(() => offered('chat', key)?.onSelect()),
    }]
  }
  const image = (id: string, key: string, Icon: LucideIcon, label: string): Cmd[] => (pictures && offered('image', key) ? [{
    id, group: 'aktionen', icon: <Icon {...ICON} />, label, run: inImages(() => offered('image', key)?.onSelect()),
  }] : [])
  const label = (key: string, otherwise: string) => {
    const now = offered('chat', key)?.label
    return typeof now === 'string' ? now : otherwise
  }
  return [
    ...entry('im-chat-suchen', 'find', Search, t('chatView.menu.find'), { hint: keys('chat.find') }),
    ...entry('fragen', 'outline', ListTree, t('chatView.menu.outline'), { hint: keys('chat.outline') }),
    ...(phone ? [] : [act('chat-daneben', Columns2, t('chatView.menu.beside'), { do: 'choose-beside' })]),
    act('lesezeichen', Bookmark, t('chatView.menu.bookmarks'), { do: 'bookmarks' }),
    ...entry('anhaengen', 'attach', Paperclip, label('attach', t('chat.composer.attach')), { always: true }),
    ...entry('diktieren', 'dictate', Mic, t('chat.composer.dictate'), { always: true, hint: keys('chat.dictate') }),
    ...entry('recherche', 'research', FileSearch, label('research', t('sources.research.menu')), { always: true }),
    ...entry('fruehere-chats', 'past', History, label('past', t('chatTools.past.turnOn')), { always: true }),
    ...entry('dateien-nennen', 'at', AtSign, t('sources.at.menu'), { always: true }),
    ...entry('zwischenfrage', 'aside', MessageCircleQuestion, t('flow.aside.open'), { hint: keys('chat.aside') }),
    ...entry('antworten-vorlesen', 'aloud', Volume2, label('aloud', t('chat.style.readOn')), { always: true }),
    ...entry('vorlagen', 'prompts', BookOpen, t('chatMore.plus.prompts'), { always: true }),
    ...entry('bildbeschreibung', 'helper', Sparkles, t('chat.composer.helper'), { always: true }),
    act('notizen', NotebookPen, t('find.notes'), { do: 'settings', tab: 'notizen' }),
    act('rollen', UserRound, t('find.personas'), { do: 'settings', tab: 'personas' }),
    act('skills', WandSparkles, t('find.skills'), { do: 'settings', tab: 'skills' }),
    ...entry('chat-anheften', 'pin', Pin, label('pin', t('find.pinChat'))),
    ...entry('chat-archivieren', 'archive', Archive, label('archive', t('find.archiveChat'))),
    ...entry('chat-kuerzen', 'condense', FoldVertical, t('flow.condense.menu')),
    ...entry('chat-weiter', 'sum', ScrollText, t('chat.menu.summarize')),
    ...entry('chat-docx', 'docx', FileText, t('find.saveChat', { format: 'Word' })),
    ...entry('chat-xlsx', 'xlsx', FileText, t('find.saveChat', { format: 'Excel' })),
    ...entry('chat-pptx', 'pptx', FileText, t('find.saveChat', { format: 'PowerPoint' })),
    ...entry('chat-html', 'html', FileText, t('find.saveChat', { format: 'HTML' })),
    ...entry('chat-md', 'md', FileText, t('find.saveChat', { format: 'Markdown' })),
    ...(copyAllowed() ? [
      ...entry('drucken', 'print', Printer, t('find.printChat')),
      ...entry('chat-kopieren', 'copy', Copy, t('find.copyChat')),
    ] : []),
    ...entry('skill-aus-chat', 'skill', WandSparkles, t('share.skills.fromChat')),
    ...VIEW_MODES.map((view): Cmd => ({
      id: `ansicht-${view}`, group: 'aktionen', icon: <Eye {...ICON} />, label: t('chatView.view.now', { view: t(VIEW_NAMES[view]) }),
      run: inChat(() => setViewMode(view)),
    })),
    ...image('foto', 'photo', ImagePlus, t('image.extras.photo.own')),
    ...image('figuren', 'edit', UsersRound, t('find.figures')),
  ]
}
