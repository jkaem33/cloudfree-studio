import { useEffect, useRef } from 'react'
import { Download, Film, Play, RotateCcw, Scissors, Square } from 'lucide-react'
import type { Video } from '../api/videos'
import { useT } from '../i18n'
import { approx } from '../lib/format'
import { isWorking } from '../state/videos'
import { useVideoProgress, VideoBar } from './VideoList'
import { downloadVideo, useVideoActions } from './videoActions'
import { Spinner } from './ui'

const ICON = { width: 14, height: 14, strokeWidth: 1.75, 'aria-hidden': true } as const

/** The film the server makes of a cut: how far it is, and what can be done with it. `finished`: it stands in the place of the preview. */
export function CutMade({ video, finished = false, onShow, onBack }: { video: Video; finished?: boolean; onShow?: (id: string) => void; onBack: () => void }) {
  const t = useT()
  const does = useVideoActions()
  const { line, percent, left } = useVideoProgress(video)
  const box = useRef<HTMLDivElement>(null)
  // it takes the place of the buttons that were used last
  useEffect(() => {
    if (!finished) return
    box.current?.focus({ preventScroll: true })
    box.current?.scrollIntoView?.({ block: 'nearest' })
  }, [finished])
  const show = onShow && (
    <button type="button" className="btn btn--secondary btn--sm" onClick={() => onShow(video.id)}>
      <Play {...ICON} /> {t('creative.timeline.show')}
    </button>
  )
  if (isWorking(video))
    return (
      <div className="timeline-made">
        <p role="status">{video.state === 'running' && !video.hold ? <Spinner size={14} /> : <Film {...ICON} />} {video.stopping ? t('video.state.stopping') : line}</p>
        <VideoBar video={video} percent={percent} />
        {left != null && !video.stopping && <p>{t('video.state.left', { time: approx(left) })}</p>}
        <p>{t('creative.timeline.goOn')}</p>
        <div className="library-tools">
          <button type="button" className="btn btn--secondary btn--sm" disabled={video.stopping} onClick={() => void does.stop(video)}>
            <Square width={10} height={10} fill="currentColor" aria-hidden /> {t('video.act.stop')}
          </button>
        </div>
      </div>
    )
  if (video.state !== 'done')
    return (
      <div className="timeline-made">
        <p role={video.state === 'failed' ? 'alert' : 'status'}>{t(video.state === 'failed' ? 'video.state.failed' : 'video.state.stopped')}. {video.error}</p>
        <div className="library-tools">
          <button type="button" className="btn btn--secondary btn--sm" onClick={() => void does.again(video)}><RotateCcw {...ICON} /> {t('video.act.retry')}</button>
        </div>
      </div>
    )
  return (
    <div className="timeline-made" ref={box} tabIndex={finished ? -1 : undefined}>
      {finished && <video className="timeline-view" controls src={video.url!} poster={video.poster ?? undefined} aria-label={video.title} />}
      <p role="status">{t('creative.timeline.ready', { title: video.title })}</p>
      <div className="library-tools">
        {show}
        <button type="button" className="btn btn--secondary btn--sm" onClick={() => downloadVideo(video)}><Download {...ICON} /> {t('models.workspace.download')}</button>
        {finished && <button type="button" className="btn btn--ghost btn--sm" onClick={onBack}><Scissors {...ICON} /> {t('creative.timeline.back')}</button>}
      </div>
    </div>
  )
}
