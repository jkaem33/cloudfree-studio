import { FolderInput } from 'lucide-react'
import type { ImportSource } from '../api/share'
import { formatDate, useT } from '../i18n'
import './chat-import.css'

/** At the top of a chat that was taken over: from where and when. */
export function ImportedFrom({ from, at }: { from: ImportSource; at: string }) {
  const t = useT()
  return (
    <p className="imported-from">
      <FolderInput width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span>{t('share.import.mark', { source: t(`share.import.source.${from}`), when: formatDate(at, { dateStyle: 'long' }) })}. {t('share.import.markHint')}</span>
    </p>
  )
}
