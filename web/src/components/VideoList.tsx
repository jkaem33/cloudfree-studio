import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Check, CircleAlert, Clapperboard, Combine, Ellipsis, ListPlus, Minimize2, Play, RotateCcw, Square, Star, Trash2 } from 'lucide-react'
import { videosApi, type Video } from '../api/videos'
import { useT } from '../i18n'
import { approx, chatDate, clock, parseDate } from '../lib/format'
import { smaller } from '../lib/videoDraft'
import { errorText } from '../state/studio'
import { hasVideo, isWorking, loadVideos, newVideo, useVideos } from '../state/videos'
import { MenuButton } from './ChatExtras'
import { cardFocus, useVideoActions, videoMenu, type VideoActions } from './videoActions'
import type { VideoSelection } from './VideoSelect'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, cx, useMediaQuery, useNow } from './ui'

const day = (s: string) => {
  const d = parseDate(s)
  return d ? `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}` : ''
}

/** How far an order is, in one line: why it waits, or how long it still takes. */
export function useVideoProgress(video: Video): { line: string; percent: number | null; left: number | null } {
  const t = useT()
  const now = useNow(video.state === 'running')
  const began = (video.started_at && parseDate(video.started_at)?.getTime()) || now
  const since = Math.max(0, (now - began) / 1000)
  const p = video.percent
  // how long it took to the last percent: the same for everybody who looks, also after the page was loaded again
  const reached = Math.max(0, (((video.percent_at && parseDate(video.percent_at)?.getTime()) || now) - began) / 1000)
  if (video.state === 'waiting') return { line: video.hold ?? t('video.state.waiting'), percent: null, left: null }
  if (video.stopping) return { line: t('video.state.stopping'), percent: video.percent, left: null }
  // between two parts it waits as well, and that says nothing about the time it takes
  if (video.hold) return { line: video.hold, percent: video.percent, left: null }
  // what this order did so far says more than an estimate, as soon as there is enough of it. Until the next percent it counts down
  const rest = p != null && p >= 12 && reached > 4 ? (reached * (100 - p)) / p + reached - since : (video.expected ?? 0) - since
  const left = rest > 0 ? rest : null
  const line = p == null ? t('video.state.starting') : t('video.state.running', { percent: p })
  return { line, percent: p, left }
}

export function VideoBar({ video, percent }: { video: Video; percent: number | null }) {
  const t = useT()
  return (
    <span className={cx('video-bar', percent == null && 'is-open')} role="progressbar" aria-label={t('video.list.progress', { title: video.title })} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent ?? undefined}>
      <i style={{ width: `${percent ?? 0}%` }} />
    </span>
  )
}

function Working({ video, does }: { video: Video; does: VideoActions }) {
  const t = useT()
  const { line, percent, left } = useVideoProgress(video)
  return (
    <div className="video-tile video-tile--work">
      <span className="video-work">
        {video.state === 'running' && !video.hold ? <Spinner size={20} /> : <Clapperboard width={22} height={22} strokeWidth={1.5} aria-hidden />}
        <span className="video-work__line">{line}</span>
        {left != null && <span className="video-work__left">{t('video.state.left', { time: approx(left) })}</span>}
      </span>
      {video.state === 'running' && <VideoBar video={video} percent={percent} />}
      {!video.stopping && (
        <button type="button" className="btn btn--secondary btn--xs video-work__stop" onClick={() => void does.stop(video)}>
          <Square width={10} height={10} fill="currentColor" aria-hidden />
          {t('video.act.stop')}
        </button>
      )}
    </div>
  )
}

function Broken({ video, does }: { video: Video; does: VideoActions }) {
  const t = useT()
  const failed = video.state === 'failed'
  const less = video.why === 'memory' && video.kind === 'clip' ? smaller(video) : null
  return (
    <div className={cx('video-tile video-tile--broken', failed && 'is-failed')}>
      <span className="video-work">
        <CircleAlert width={20} height={20} strokeWidth={1.75} aria-hidden />
        <span className="video-work__line">{t(failed ? 'video.state.failed' : 'video.state.stopped')}</span>
        {video.error && <span className="video-work__why">{video.error}</span>}
      </span>
      {video.kind !== 'file' && (
        <div className="video-work__ways">
          {less && (
            <button type="button" className="btn btn--secondary btn--xs" onClick={() => newVideo({ like: less })}>
              <Minimize2 width={12} height={12} aria-hidden />
              {t('video.act.smaller')}
            </button>
          )}
          <button type="button" className="btn btn--secondary btn--xs" onClick={() => void does.again(video)}>
            <RotateCcw width={12} height={12} aria-hidden />
            {t('video.act.retry')}
          </button>
        </div>
      )}
    </div>
  )
}

function Finished({ video, onOpen, onPick }: { video: Video; onOpen: (id: string) => void; onPick: OnPick }) {
  const t = useT()
  const [near, setNear] = useState(false)
  const calm = useMediaQuery('(prefers-reduced-motion: reduce)')
  return (
    <button
      type="button"
      className={cx('video-tile', isWide(video) && 'video-tile--wide')}
      data-video-id={video.id}
      aria-label={`${t('video.list.open', { title: video.title })}, ${clock(video.duration)}`}
      onClick={(e) => { if (!onPick(video.id, { toggle: e.metaKey || e.ctrlKey, range: e.shiftKey })) onOpen(video.id) }}
      onPointerEnter={(e) => { if (e.pointerType === 'mouse') setNear(true) }}
      onPointerLeave={() => setNear(false)}
    >
      {video.poster ? <img src={video.poster} alt="" loading="lazy" decoding="async" /> : <video src={video.url!} preload="metadata" muted playsInline tabIndex={-1} aria-hidden />}
      {near && !calm && <video className="video-tile__preview" src={video.url!} autoPlay muted loop playsInline tabIndex={-1} aria-hidden />}
      <span className="video-tile__play" aria-hidden><Play width={18} height={18} fill="currentColor" strokeWidth={0} /></span>
      <span className="video-tile__time" aria-hidden>{clock(video.duration)}</span>
    </button>
  )
}

/** Landscape fills its tile; anything else is shown whole. */
const isWide = (v: Video) => v.width / Math.max(1, v.height) > 1.3

/** The name in a field, in the place of the name. */
function Rename({ video, onDone }: { video: Video; onDone: (title: string) => void }) {
  const t = useT()
  const field = useRef<HTMLInputElement>(null)
  // the menu it was chosen from still gives its focus back
  useEffect(() => { requestAnimationFrame(() => { field.current?.focus(); field.current?.select() }) }, [])
  return (
    <input
      ref={field}
      className="rename-input"
      aria-label={t('video.player.name')}
      maxLength={120}
      defaultValue={video.title}
      onBlur={(e) => onDone(e.target.value.trim())}
      onKeyDown={(e) => {
        if (e.key === 'Escape') { e.stopPropagation(); e.currentTarget.value = '' }
        else if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
        cardFocus(video.id)()
        e.currentTarget.blur()
      }}
    />
  )
}

type OnPick = (id: string, keys: { toggle?: boolean; range?: boolean }) => boolean

/** `picked` is null while nothing is being chosen, `joined`: its scene has been put together already. */
const Card = memo(function Card({ video, does, more, picked, joined, onOpen, onPick }: {
  video: Video
  does: VideoActions
  more: { models: boolean; animates: boolean }
  picked: boolean | null
  joined: boolean
  onOpen: (id: string) => void
  onPick: OnPick
}) {
  const t = useT()
  const [naming, setNaming] = useState(false)
  const done = video.state === 'done' && !!video.url
  const working = isWorking(video)
  const choosing = picked !== null && !working
  return (
    <li className={cx('video-card', picked && 'is-picked')} data-card={video.id}>
      <div className="video-card__pic">
        <div inert={choosing}>
          {done ? <Finished video={video} onOpen={onOpen} onPick={onPick} /> : working ? <Working video={video} does={does} /> : <Broken video={video} does={does} />}
        </div>
        {choosing && (
          <button type="button" className="video-card__pick" aria-pressed={picked} aria-label={video.title} onMouseDown={(e) => { if (e.shiftKey) e.preventDefault() }} onClick={(e) => onPick(video.id, { toggle: true, range: e.shiftKey })}>
            <span className={cx('tile__check', picked && 'is-on')} aria-hidden>{picked && <Check width={14} height={14} strokeWidth={2.5} />}</span>
          </button>
        )}
      </div>
      <div className="video-card__foot">
        {naming ? <Rename video={video} onDone={(title) => { setNaming(false); if (title && title !== video.title) void does.change(video, { title }) }} />
          : <span className="video-card__title" title={video.title}>{video.title}</span>}
        {done && (
          <IconButton label={t(video.favorite ? 'video.list.unfavorite' : 'video.list.favorite')} size="sm" aria-pressed={video.favorite} className={cx('video-card__star', video.favorite && 'is-on')} onClick={() => void does.change(video, { favorite: !video.favorite })}>
            <Star width={15} height={15} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        {video.state !== 'running' && picked === null && (
          <MenuButton float label={t('video.list.more', { title: video.title })} className="icon-btn icon-btn--sm" items={videoMenu(video, does, t, more, {
            open: done ? () => onOpen(video.id) : undefined,
            rename: () => setNaming(true),
            select: () => onPick(video.id, { toggle: true }),
          })}>
            <Ellipsis width={16} height={16} strokeWidth={1.75} aria-hidden />
          </MenuButton>
        )}
      </div>
      {video.note && <p className="video-card__note">{video.note}</p>}
      {done && video.unfinished && more.models ? (
        <div className="video-card__ways">
          <button type="button" className="btn btn--secondary btn--xs" onClick={() => void does.again(video, true)}>
            <ListPlus width={12} height={12} aria-hidden />
            {t('video.act.finish')}
          </button>
        </div>
      ) : done && !joined && !!video.follows && hasVideo(video.follows) && (
        <div className="video-card__ways">
          <button type="button" className="btn btn--secondary btn--xs" onClick={() => void does.join(video)}>
            <Combine width={12} height={12} aria-hidden />
            {t('video.act.join')}
          </button>
        </div>
      )}
    </li>
  )
})

/** What can be done depends on the models that are there. */
export const useAbilities = () => {
  const models = useVideos((s) => s.models)
  return useMemo(() => ({ models: models.length > 0, animates: models.some((m) => !m.text_only) }), [models])
}

/** The videos, those in progress first, then day by day. */
export function VideoList({ videos, does, selection, onOpen }: { videos: Video[]; does: VideoActions; selection: VideoSelection; onOpen: (id: string) => void }) {
  const t = useT()
  const more = useAbilities()
  const all = useVideos((s) => s.videos)
  const joined = useMemo(() => new Set(all.map((v) => v.joins)), [all])
  // the cards are drawn again only when they change, not with every click on another one
  const pick = useRef(selection.pick)
  useEffect(() => { pick.current = selection.pick })
  const onPick = useCallback<OnPick>((id, keys) => pick.current(id, keys), [])
  const groups = useMemo(() => {
    const out: { key: string; label: string; videos: Video[] }[] = []
    // the one that is running comes first, the others in the order they will start
    const now = videos.filter(isWorking).sort((a, b) => Number(b.state === 'running') - Number(a.state === 'running') || a.created_at.localeCompare(b.created_at))
    if (now.length) out.push({ key: 'now', label: t('video.list.now'), videos: now })
    for (const video of videos) {
      if (isWorking(video)) continue
      const key = day(video.created_at)
      const last = out.at(-1)
      if (last?.key === key) last.videos.push(video)
      else out.push({ key, label: key === day(new Date().toISOString()) ? t('common.time.today') : chatDate(video.created_at), videos: [video] })
    }
    return out
  }, [videos, t])
  return groups.map((g) => (
    <section key={g.key} className="feed__group" aria-label={g.label}>
      <h2 className="feed__day">{g.label}</h2>
      <ul className="video-grid">
        {g.videos.map((video) => <Card key={video.id} video={video} does={does} more={more} picked={selection.videos.length ? selection.has(video.id) : null} joined={joined.has(video.id)} onOpen={onOpen} onPick={onPick} />)}
      </ul>
    </section>
  ))
}

/** Deleted videos: back into the list, or out of Studio. */
export function VideoTrash() {
  const t = useT()
  const does = useVideoActions()
  const count = useVideos((s) => s.trash)
  const [videos, setVideos] = useState<Video[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [tried, setTried] = useState(0)
  const [asking, setAsking] = useState(false)
  useEffect(() => {
    let here = true
    videosApi.trash().then((r) => { if (here) { setVideos(r.videos); setError(null) } }).catch((err) => { if (here) setError(errorText(err)) })
    return () => { here = false }
  }, [count, tried])
  const empty = async () => {
    setBusy('all')
    await does.purge(...videos!)
    setBusy(null)
    setAsking(false)
    setTried((n) => n + 1)
  }
  const run = async (video: Video, work: (video: Video) => Promise<boolean>) => {
    setBusy(video.id)
    if (await work(video)) setVideos((all) => all?.filter((v) => v.id !== video.id) ?? null)
    setBusy(null)
    void loadVideos()
  }
  if (error) return <div className="feed__state"><ErrorNote onRetry={() => setTried((n) => n + 1)}>{t('video.list.failed')} {error}</ErrorNote></div>
  if (!videos) return <div className="feed__state"><Spinner size={18} label={t('video.list.loading')} /></div>
  if (!videos.length)
    return (
      <div className="feed-empty feed-empty--small">
        <h2 className="feed-empty__title">{t('video.list.emptyTrash')}</h2>
        <p className="feed-empty__text">{t('video.list.emptyTrashText')}</p>
      </div>
    )
  return (
    <>
      <div className="video-trash__head">
        <p className="trash__note">{t('video.list.trashNote')}</p>
        <button type="button" className="btn btn--secondary btn--sm" disabled={!!busy} onClick={() => setAsking(true)}>
          <Trash2 width={14} height={14} strokeWidth={1.75} aria-hidden />
          {t('video.list.emptyAll')}
        </button>
      </div>
      <ConfirmDialog open={asking} title={t('video.list.emptyAllTitle')} confirmLabel={t('video.list.emptyAll')} danger busy={busy === 'all'} onConfirm={() => void empty()} onCancel={() => setAsking(false)}>
        <p>{t('video.list.emptyAllText', { count: videos.length })}</p>
      </ConfirmDialog>
      <ul className="video-grid">
        {videos.map((video) => (
          <li key={video.id} className="video-card" data-card={video.id}>
            <div className={cx('video-tile', isWide(video) && 'video-tile--wide')}>
              {video.poster ? <img src={video.poster} alt="" loading="lazy" decoding="async" /> : <span className="video-work"><Clapperboard width={22} height={22} strokeWidth={1.5} aria-hidden /></span>}
              {video.duration > 0 && <span className="video-tile__time">{clock(video.duration)}</span>}
            </div>
            <div className="video-card__foot"><span className="video-card__title" title={video.title}>{video.title}</span></div>
            <div className="video-card__ways">
              <button type="button" className="btn btn--secondary btn--xs" disabled={busy === video.id || busy === 'all'} onClick={() => void run(video, does.restore)}>
                <RotateCcw width={12} height={12} aria-hidden />
                {t('video.act.restore')}
              </button>
              <button type="button" className="btn btn--secondary btn--xs" disabled={busy === video.id || busy === 'all'} onClick={() => void run(video, does.purge)}>
                <Trash2 width={12} height={12} aria-hidden />
                {t('video.act.purge')}
              </button>
            </div>
          </li>
        ))}
      </ul>
    </>
  )
}
