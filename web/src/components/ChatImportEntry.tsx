import { FolderInput } from 'lucide-react'
import { useT } from '../i18n'
import { importOffered, importOpen } from '../lib/chatImport'
import { useStudio } from '../state/studio'
import { ActionRow, Section } from './Settings'
import './chat-import.css'

const useOffered = () => importOffered(useStudio().status)

/** Settings › "Chats from other apps". */
export function ChatImportSection() {
  const t = useT()
  if (!useOffered()) return null
  return (
    <Section title={t('share.import.label')}>
      <ActionRow label={t('share.import.title')} hint={t('share.import.hint')} action={t('share.import.open')} onClick={() => importOpen.set(true)} />
    </Section>
  )
}

/** At the end of the chat list. */
export function ChatImportNav() {
  const t = useT()
  if (!useOffered()) return null
  return (
    <button type="button" className="nav-item chat-import-nav" onClick={() => importOpen.set(true)}>
      <FolderInput width={16} height={16} strokeWidth={1.75} aria-hidden />
      <span>{t('share.import.entry')}</span>
    </button>
  )
}
