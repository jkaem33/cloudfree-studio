import { useState, type RefObject } from 'react'
import { AtSign, FileSearch } from 'lucide-react'
import type { ChatSource, SourceFile } from '../api/sources'
import type { KnowledgeStatus } from '../api/types'
import { useT } from '../i18n'
import { openSettingsAt } from '../state/more'
import { useAtMenu } from './AtMenu'
import type { MenuEntry } from './ChatExtras'
import { CHATS_MAX, ComposerChats, useChatSources } from './ChatSources'
import { ResearchChosen } from './ResearchCard'
import type { SlashEntry } from './SlashMenu'
import { useToast } from './ui'

/** What a question brings along besides files: the "@" list, earlier chats, and the research before the answer. */
export function useComposerSources({ here, text, setText, input, chatId, disabled, knowledge, onFile }: {
  /** Name of the unsent message (`chatDraft`). */
  here: string
  text: string
  setText: (text: string) => void
  input: RefObject<HTMLTextAreaElement | null>
  chatId: string | null
  disabled: boolean
  /** null: the folders cannot be searched here at all (Enterprise, no model for it). */
  knowledge: KnowledgeStatus | null
  onFile: (file: SourceFile) => void
}) {
  const t = useT()
  const toast = useToast()
  const { chosen, add, remove, take, move } = useChatSources(here)
  const [researches, setResearches] = useState<Record<string, boolean>>({})
  const research = !!knowledge?.folders && !!researches[here]
  const setResearch = (chat: string, on: boolean) => setResearches(({ [chat]: _, ...rest }) => (on ? { ...rest, [chat]: true } : rest))
  const at = useAtMenu({
    text, setText, input, chatId, disabled, onFile,
    chosen: chosen.map((c) => c.id),
    onChat: (chat) => {
      if (!add(chat)) toast(t('sources.chats.tooMany', { count: CHATS_MAX }), 'error')
    },
  })
  const back = () => input.current?.focus()
  const shareFolder = () => openSettingsAt(t('chat.knowledge.title'))
  const icon = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const

  return {
    /** As the message carries them. */
    chosen: chosen.map((c): ChatSource => ({ id: c.id, title: c.title, date: c.updated_at })),
    research,
    /** Sending: they leave the field at once; `done(false, …)` brings them back to the message `home`. */
    take: () => {
      const done = take()
      setResearch(here, false)
      return (sent: boolean, home: string) => {
        done(sent)
        if (!sent && research) setResearch(home, true)
      }
    },
    /** The next question starts with a research; without a shared folder: to the place where one is shared. */
    startResearch: knowledge ? () => (knowledge.folders ? (setResearch(here, true), back()) : shareFolder()) : null,
    move: (from: string, to: string) => {
      move(from, to)
      // the state itself, not `researches`: sending has just taken it out of a new chat
      setResearches((all) => {
        if (!all[from]) return all
        const { [from]: _, ...rest } = all
        return { ...rest, [to]: true }
      })
    },
    menu: at.menu,
    field: at.field,
    onKeyDown: at.onKeyDown,
    chips: (
      <>
        <ComposerChats chats={chosen} onRemove={(id) => { remove(id); back() }} />
        {research && <ResearchChosen onRemove={() => { setResearch(here, false); back() }} />}
      </>
    ),
    plus: [
      { key: 'at', label: t('sources.at.menu'), hint: t('sources.at.menuHint'), icon: <AtSign {...icon} />, onSelect: () => at.insert() },
      ...(knowledge
        ? [{
            key: 'research', label: research ? t('sources.research.without') : t('sources.research.menu'),
            hint: knowledge.folders ? t('sources.research.menuHint') : t('sources.research.menuNoFolder'),
            icon: <FileSearch {...icon} />, onSelect: () => (knowledge.folders ? (setResearch(here, !research), back()) : shareFolder()),
          }]
        : []),
    ] satisfies MenuEntry[],
    slash: [
      // the "/" is gone by then, and with it the text
      { key: 'at', label: t('sources.at.menu'), hint: '@', icon: <AtSign {...icon} />, run: () => at.insert('') },
      ...(knowledge?.folders
        ? [{ key: 'research', label: research ? t('sources.research.without') : t('sources.research.menu'), icon: <FileSearch {...icon} />, run: () => setResearch(here, !research) }]
        : []),
    ] satisfies SlashEntry[],
  }
}
