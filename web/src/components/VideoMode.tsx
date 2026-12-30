import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Clapperboard, Menu } from 'lucide-react'
import { useT } from '../i18n'
import { integer } from '../lib/format'
import { loadVideoDraft, type VideoDraft } from '../lib/videoDraft'
import { MODELS_EVENT } from '../state/studio'
import { loadVideos, showShelf, useVideos, type VideoStart } from '../state/videos'
import { VideoComposer } from './VideoComposer'
import { VideoList, VideoTrash } from './VideoList'
import { VideoPlayer } from './VideoPlayer'
import { ErrorNote, IconButton, PHONE_QUERY, Spinner, cx, useMediaQuery } from './ui'
import '../styles/images.css'
import '../styles/video.css'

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

/** The video area: what was made and is being made above, what the next one is made from below. */
export function VideoMode({ active, videoId, onOpen, showMenuButton, onOpenDrawer, drawerOpen, focus, start }: VideoModeProps) {
  const t = useT()
  const compact = useMediaQuery(PHONE_QUERY)
  const { videos, shelf, loaded, failed, models, blocked, trash } = useVideos((s) => s)
  const scroll = useRef<HTMLDivElement>(null)
  const [way, setWay] = useState<VideoDraft['way']>(() => loadVideoDraft().way)
  const [own, setOwn] = useState(0)
  const firstRun = loaded && shelf === 'all' && videos.length === 0
  const shown = useMemo(() => (shelf === 'favorites' ? videos.filter((v) => v.favorite) : videos), [videos, shelf])
  const playable = useMemo(() => shown.filter((v) => v.url && v.state === 'done'), [shown])

  // a video model was downloaded or removed: the area can do more or less now
  useEffect(() => {
    const on = (e: Event) => {
      const state = (e as CustomEvent<{ state?: string } | undefined>).detail?.state
      if (state === 'installed' || state === 'not_installed') void loadVideos()
    }
    window.addEventListener(MODELS_EVENT, on)
    return () => window.removeEventListener(MODELS_EVENT, on)
  }, [])
  // coming back after a while: another window may have changed something while the events were away
  useEffect(() => { if (active) void loadVideos() }, [active])
  // a new order comes with its own view: it must not stay hidden behind the favorites or the trash
  useEffect(() => { if (start) showShelf('all') }, [start])

  // an address of a video that is not here (deleted, or not one of the favorites)
  const known = !videoId || playable.some((v) => v.id === videoId)
  useEffect(() => {
    if (!active || !loaded || known) return
    if (shelf !== 'all' && videos.some((v) => v.id === videoId && v.url)) showShelf('all')
    else onOpen(null, true)
  }, [active, loaded, known, shelf, videos, videoId, onOpen])

  const ordered = useCallback(() => {
    showShelf('all')
    scroll.current?.scrollTo({ top: 0, behavior: 'smooth' })
  }, [])
  const missing = way === 'clip' && !models.length
  const count = shelf === 'trash' ? trash : shown.length

  return (
    <main id="video-main" tabIndex={-1} className={cx('pane images videos', firstRun && 'images--empty')} aria-label={t('video.title')} hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton label={t('common.a11y.openSidebar')} onClick={onOpenDrawer} className="pane-head__menu" aria-expanded={drawerOpen} aria-controls="sidebar">
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title">
          {t(shelf === 'all' ? 'video.title' : `video.shelf.${shelf}`)}
          {count > 0 && (
            <span className="pane-head__count">
              <span className="sr-only">: </span>
              {integer(count)}
            </span>
          )}
        </h1>
        {compact && shelf !== 'all' && (
          <IconButton label={t('video.new')} onClick={() => { showShelf('all'); setOwn((n) => n + 1) }}>
            <Clapperboard width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
      </header>
      <div className="feed-scroll" ref={scroll}>
        <div className="feed">
          {shelf === 'trash' ? (
            <VideoTrash />
          ) : failed && !loaded ? (
            <div className="feed__state"><ErrorNote onRetry={() => void loadVideos()}>{t('video.list.failed')}</ErrorNote></div>
          ) : !loaded ? (
            <div className="feed__state"><Spinner size={18} label={t('video.list.loading')} /></div>
          ) : firstRun ? (
            !blocked && !missing && (
              <div className="feed-empty">
                <h2 className="feed-empty__title">{t(way === 'film' ? 'video.first.filmTitle' : 'video.first.clipTitle')}</h2>
                <p className="feed-empty__text">{t(way === 'film' ? 'video.first.filmText' : 'video.first.clipText')}</p>
              </div>
            )
          ) : shown.length === 0 ? (
            <div className="feed-empty feed-empty--small">
              <h2 className="feed-empty__title">{t('video.list.emptyFavorites')}</h2>
              <p className="feed-empty__text">{t('video.list.emptyFavoritesText')}</p>
            </div>
          ) : (
            <VideoList videos={shown} onOpen={onOpen} />
          )}
        </div>
      </div>
      {/* stays in place while the trash is open, so nothing that was begun is lost */}
      <div hidden={shelf === 'trash'} className="video-dock">
        <VideoComposer active={active && shelf !== 'trash'} compact={compact} firstRun={firstRun} focus={focus + own} start={start} onWay={setWay} onOrdered={ordered} />
      </div>
      {active && videoId && known && (
        <VideoPlayer videos={playable} id={videoId} onId={(id) => onOpen(id, true)} onClose={() => onOpen(null, true)} />
      )}
    </main>
  )
}
