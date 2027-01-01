import {
  Archive, AtSign, BookOpen, Bookmark, Brain, Columns2, Copy, Eye, FileSearch, FileText, FoldVertical, FolderInput, Gauge, History, ImagePlus, ListTree, MessageCircleQuestion,
  Mic, NotebookPen, Paperclip, Pencil, Pin, Printer, RotateCw, ScrollText, Search, SlidersHorizontal, Sparkles, Trash2, UserRound, UsersRound, Volume2, WandSparkles, type LucideIcon,
} from 'lucide-react'
import { VIEW_MODES, chatAction, type ChatAction } from '../lib/chatView'
import { offered, offers, type Offer } from '../lib/offers'
import type { ShortcutId } from '../lib/shortcuts'
import { t } from '../i18n'
import type { Cmd } from './paletteCommands'
import { Keys } from './ShortcutKeys'
import { copyAllowed } from './ui'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const

interface Options {
  phone: boolean
  /** Pictures can be made on this computer. */
  pictures: boolean
  /** Brings the chat, or the images, on the screen, then runs. */
  inChat: (run: () => void) => () => void
  inImages: (run: () => void) => () => void
}

/**
 * The palette for the chat: everything its menus and the menu of its last answer offer. The usual ones have other
 * words, an icon and the reason when they cannot run; whatever else stands in a menu follows by its name.
 */
export function chatCommands({ phone, pictures, inChat, inImages }: Options): Cmd[] {
  const keys = (id: ShortcutId) => <span className="palette__keys" aria-hidden><Keys id={id} /></span>
  const act = (id: string, Icon: LucideIcon, label: string, action: ChatAction): Cmd => ({
    id, group: 'aktionen', icon: <Icon {...ICON} />, label, run: inChat(() => chatAction(action)),
  })
  // these have a command already: the talk (moreCommands.tsx), and below the personas and the skills
  const own = new Set(['talk', 'settings', 'edit', 'skills'])
  /** In front of a choice stands what it is a choice of: "Answer style: Short". It is looked up by its own name first. */
  const choice = (o: Offer) => (o.menu ? { label: `${o.menu}: ${o.label}`, name: String(o.label), words: o.menu } : { label: o.name ?? o.label })
  /** `always`: not there means that this computer does not have it; the others wait for a chat with an answer. */
  const entry = (id: string, key: string, Icon: LucideIcon, label: string, more: { always?: boolean; hint?: Cmd['hint'] } = {}): Cmd[] => {
    own.add(key)
    const now = offered('chat', key)
    if (!now && more.always) return []
    return [{
      id, group: 'aktionen', icon: <Icon {...ICON} />, label: now?.name ?? label, words: now?.menu, hint: more.hint,
      disabled: now && !now.disabled ? null : t('find.needsChat'),
      run: inChat(() => offered('chat', key)?.onSelect()),
    }]
  }
  const pick = (id: string, key: string, Icon: LucideIcon): Cmd[] => {
    const now = offered('chat', key)
    return now ? entry(id, key, Icon, '').map((cmd) => ({ ...cmd, ...choice(now) })) : []
  }
  const image = (id: string, key: string, Icon: LucideIcon, label: string): Cmd[] => (pictures && offered('image', key) ? [{
    id, group: 'aktionen', icon: <Icon {...ICON} />, label, run: inImages(() => offered('image', key)?.onSelect()),
  }] : [])
  const label = (key: string, otherwise: string) => {
    const now = offered('chat', key)?.label
    return typeof now === 'string' ? now : otherwise
  }
  const rest = (area: 'chat' | 'answer'): Cmd[] => offers(area).filter((o) => !o.disabled && (area === 'answer' || !own.has(o.key))).map((o) => ({
    id: `menu-${area}-${o.path}`, group: 'aktionen', icon: o.icon ?? <SlidersHorizontal {...ICON} />, ...choice(o),
    sub: area === 'answer' ? t('find.lastAnswer') : o.hint,
    run: inChat(() => offers(area).find((x) => x.path === o.path)?.onSelect()),
  }))
  const known = [
    ...entry('im-chat-suchen', 'find', Search, t('chatView.menu.find'), { hint: keys('chat.find') }),
    ...entry('fragen', 'outline', ListTree, t('chatView.menu.outline'), { hint: keys('chat.outline') }),
    ...(phone ? [] : entry('chat-daneben', 'beside', Columns2, t('chatView.menu.beside'), { always: true })),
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
    ...pick('denken-voll', 'full', Brain),
    ...pick('denken-kurz', 'short', Brain),
    ...pick('denken-aus', 'off', Brain),
    ...pick('genau', 'praezise', SlidersHorizontal),
    ...pick('genau-normal', 'normal', SlidersHorizontal),
    ...pick('kreativ', 'kreativ', SlidersHorizontal),
    act('notizen', NotebookPen, t('find.notes'), { do: 'settings', tab: 'notizen' }),
    act('rollen', UserRound, t('find.personas'), { do: 'settings', tab: 'personas' }),
    act('skills', WandSparkles, t('find.skills'), { do: 'settings', tab: 'skills' }),
    ...entry('neu-antworten', 'same', RotateCw, t('flow.model.regenerate')),
    ...entry('chat-umbenennen', 'rename', Pencil, t('find.renameChat')),
    ...entry('chat-anheften', 'pin', Pin, t('find.pinChat')),
    ...entry('chat-projekt', 'project', FolderInput, t('find.chatToProject')),
    ...entry('chat-archivieren', 'archive', Archive, t('find.archiveChat')),
    ...entry('chat-loeschen', 'delete', Trash2, t('find.deleteChat')),
    ...entry('chat-voll', 'meter', Gauge, t('chat.meter.open')),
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
    ...VIEW_MODES.flatMap((view) => pick(`ansicht-${view}`, `view-${view}`, Eye)),
    ...image('foto', 'photo', ImagePlus, t('image.extras.photo.own')),
    ...image('figuren', 'edit', UsersRound, t('find.figures')),
  ]
  return [...known, ...rest('chat'), ...rest('answer')]
}
