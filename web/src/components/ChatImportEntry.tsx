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

/** In the empty chat list: whoever comes from another app brings the chats along. */
export function ChatImportLink() {
  const t = useT()
  if (!useOffered()) return null
  return (
    <button type="button" className="link-btn chat-import-link" onClick={() => importOpen.set(true)}>
      {t('share.import.fromApps')}
    </button>
  )
}
