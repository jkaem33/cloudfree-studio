import { FolderInput } from 'lucide-react'
import type { Status } from '../api/types'
import { t } from '../i18n'
import { importOffered, importOpen } from '../lib/chatImport'
import type { Cmd } from './Controls'

/** Commands of the palette for chats from other apps. */
export function shareCommands(status: Status | null | undefined): Cmd[] {
  if (!importOffered(status)) return []
  return [{
    id: 'chats-uebernehmen',
    group: 'aktionen',
    icon: <FolderInput width={16} height={16} strokeWidth={1.75} aria-hidden />,
    label: t('share.import.title'),
    text: t('share.import.words'),
    // after the palette has given the focus back
    run: () => requestAnimationFrame(() => importOpen.set(true)),
  }]
}
