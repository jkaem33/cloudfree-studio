/** Says that a video is ready, or did not work, when the person is somewhere else. */
import { useEffect, useRef } from 'react'
import { useToast } from '../components/ui'
import { t } from '../i18n'
import { notifyMac, studioInBackground } from '../lib/notify'
import { followed, isWorking, watchVideos } from './videos'

/** `here`: is the list of videos on the screen? It shows the new video itself, so no message covers it. */
export function useVideoNotice(here: () => boolean, open: (id: string | null) => void) {
  const toast = useToast()
  const now = useRef({ here, open, toast })
  now.current = { here, open, toast }
  useEffect(() => watchVideos((video, was) => {
    if (!isWorking(was) || (video.state !== 'done' && video.state !== 'failed')) return
    const done = video.state === 'done'
    const show = () => now.current.open(done ? video.id : null)
    // the text for the computer names no title: macOS keeps notifications in its history
    if (studioInBackground()) notifyMac(t(done ? 'video.act.doneAway' : 'video.act.failedAway'), t('video.act.notice'), { tag: `video-${video.id}`, onOpen: show })
    if (now.current.here() || followed.has(video.id)) return
    now.current.toast(t(done ? 'video.act.done' : 'video.act.failed', { title: video.title }), done ? 'neutral' : 'error', { label: t('video.act.show'), onClick: show })
  }), [])
}
