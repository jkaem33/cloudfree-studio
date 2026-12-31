import { useRef, useState } from 'react'
import { Clapperboard, Film, Images, Scissors, Star, Trash2, Upload } from 'lucide-react'
import { videosApi, type Video } from '../api/videos'
import { useT } from '../i18n'
import { approx, integer } from '../lib/format'
import { openTool } from '../lib/workspaceTools'
import { errorText } from '../state/studio'
import { isWorking, putVideo, showShelf, useVideos, type VideoShelf, type VideoStart } from '../state/videos'
import { FilePicker } from './FileField'
import { useVideoProgress, VideoBar } from './VideoList'
import { Spinner, cx, useToast } from './ui'

const ICON = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const

function NowRow({ video, onShow }: { video: Video; onShow: () => void }) {
  const { line, percent, left } = useVideoProgress(video)
  return (
    <li>
      <button type="button" className="side-job" title={video.title} aria-label={`${video.title}: ${line}`} onClick={onShow}>
        <span className="side-job__row">
          <span className="side-job__name">{video.title}</span>
          <span className="side-job__step">{percent != null ? `${percent} %` : ''}{left != null && ` · ${approx(left)}`}</span>
        </span>
        {video.state === 'running' && <VideoBar video={video} percent={percent} />}
      </button>
    </li>
  )
}

/** Sidebar of the video area: a new one, what is being made, the shelves, and what else belongs to videos. */
export function VideoNav({ openId, aside, onNew, onOpen }: { openId: string | null; aside: boolean; onNew: (start?: VideoStart) => void; onOpen: (id: string | null) => void }) {
  const t = useT()
  const toast = useToast()
  const videos = useVideos((s) => s.videos)
  const trash = useVideos((s) => s.trash)
  const shelf = useVideos((s) => s.shelf)
  const picker = useRef<HTMLInputElement>(null)
  const [adding, setAdding] = useState(false)
  const now = videos.filter(isWorking).sort((a, b) => Number(b.state === 'running') - Number(a.state === 'running') || a.created_at.localeCompare(b.created_at))
  const show = (to: VideoShelf) => {
    showShelf(to)
    onOpen(null)
  }
  const shelves: { id: VideoShelf; icon: React.ReactNode; count: number }[] = [
    { id: 'all', icon: <Film {...ICON} />, count: videos.length },
    { id: 'favorites', icon: <Star {...ICON} />, count: videos.filter((v) => v.favorite).length },
    { id: 'trash', icon: <Trash2 {...ICON} />, count: trash },
  ]
  const add = async (file: File) => {
    setAdding(true)
    try {
      putVideo(await videosApi.keep(file, file.name.replace(/\.[^.]+$/, '')))
      show('all')
      toast(t('video.nav.added'))
    } catch (err) {
      toast(errorText(err), 'error')
    } finally {
      setAdding(false)
    }
  }
  return (
    <>
      <div className="sidebar__action">
        <button type="button" className="new-chat" onClick={() => { showShelf('all'); onNew({ way: 'clip' }) }}>
          <Clapperboard {...ICON} className="new-chat__icon" />
          <span>{t('video.new')}</span>
        </button>
      </div>
      <div className="sidebar__list sidebar__list--image">
        {now.length > 0 && (
          <section className="side-group" aria-labelledby="side-video-now">
            <h2 className="sidebar__label" id="side-video-now">{t('video.nav.now')}</h2>
            <ul className="side-jobs">
              {now.map((video) => <NowRow key={video.id} video={video} onShow={() => show('all')} />)}
            </ul>
          </section>
        )}
        <section className="side-group" aria-labelledby="side-videos">
          <h2 className="sidebar__label" id="side-videos">{t('video.nav.yours')}</h2>
          <ul className="side-views">
            {shelves.map((s) => (
              <li key={s.id}>
                <button type="button" className={cx('nav-item', shelf === s.id && !aside && !openId && 'is-on')} aria-pressed={shelf === s.id && !aside} onClick={() => show(s.id)}>
                  {s.icon}
                  <span>{t(`video.shelf.${s.id}`)}</span>
                  {s.count > 0 && <span className="nav-item__count">{integer(s.count)}</span>}
                </button>
              </li>
            ))}
          </ul>
        </section>
        <section className="side-group" aria-labelledby="side-video-more">
          <h2 className="sidebar__label" id="side-video-more">{t('video.nav.more')}</h2>
          <ul className="side-views">
            <li>
              <button type="button" className="nav-item" onClick={() => { showShelf('all'); onNew({ way: 'film' }) }}>
                <Images {...ICON} />
                <span>{t('video.nav.fromPictures')}</span>
              </button>
            </li>
            <li>
              <button type="button" className="nav-item" onClick={() => openTool('film')}>
                <Scissors {...ICON} />
                <span>{t('video.nav.cut')}</span>
              </button>
            </li>
            <li>
              <button type="button" className="nav-item" disabled={adding} onClick={() => picker.current?.click()}>
                {adding ? <Spinner size={16} /> : <Upload {...ICON} />}
                <span>{t(adding ? 'video.nav.adding' : 'video.nav.add')}</span>
              </button>
              <FilePicker picker={picker} accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov,.m4v" onFiles={([file]) => void add(file)} />
            </li>
          </ul>
        </section>
      </div>
    </>
  )
}
