import type { VideoStart } from '../state/videos'
import { useT } from '../i18n'

export interface VideoModeProps {
  active: boolean
  videoId: string | null
  onOpen: (id: string | null, replace?: boolean) => void
  showMenuButton: boolean
  onOpenDrawer: (e?: React.MouseEvent) => void
  drawerOpen: boolean
  /** Counts up when the prompt field is to get the focus. */
  focus: number
  start: { seq: number; start: VideoStart } | null
}

export function VideoMode({ active }: VideoModeProps) {
  const t = useT()
  return <main className="pane" hidden={!active}><h1>{t('video.title')}</h1></main>
}
