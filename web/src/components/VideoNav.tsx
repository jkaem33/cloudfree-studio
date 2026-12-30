import { Clapperboard } from 'lucide-react'
import { useT } from '../i18n'
import type { VideoStart } from '../state/videos'

export function VideoNav({ onNew }: { openId: string | null; aside: boolean; onNew: (start?: VideoStart) => void; onOpen: (id: string | null) => void }) {
  const t = useT()
  return (
    <>
      <div className="sidebar__action">
        <button type="button" className="new-chat" onClick={() => onNew()}>
          <Clapperboard width={16} height={16} strokeWidth={1.75} aria-hidden className="new-chat__icon" />
          <span>{t('video.new')}</span>
        </button>
      </div>
      <div className="sidebar__list" />
    </>
  )
}
