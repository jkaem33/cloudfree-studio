import { Film, Images } from 'lucide-react'
import type { Status } from '../api/types'
import { t } from '../i18n'
import { toolBlocked } from '../lib/policy'
import { newVideo, showShelf } from '../state/videos'
import type { Cmd } from './Controls'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const

/** Commands of the palette for the video area. "New video" is one of the start page (startCommands.tsx). */
export function videoCommands(status: Status | null | undefined, open: () => void): Cmd[] {
  return [
    ...(toolBlocked(status, 'video') ? [] : [{
      id: 'video-film', group: 'aktionen', icon: <Images {...ICON} />, label: t('video.nav.fromPictures'), sub: t('video.palette.filmSub'), text: t('video.palette.filmWords'),
      run: () => requestAnimationFrame(() => newVideo({ way: 'film' })),
    }] satisfies Cmd[]),
    { id: 'video-liste', group: 'aktionen', icon: <Film {...ICON} />, label: t('video.palette.open'), text: t('video.palette.openWords'), run: () => { showShelf('all'); open() } },
  ]
}
