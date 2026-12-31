import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Info, Star, Trash2, X } from 'lucide-react'
import type { Video } from '../api/videos'
import { useT } from '../i18n'
import { duration, fullDate, sizeLabel, strengthText } from '../lib/format'
import { formatBytes } from '../lib/models'
import { pressed } from '../lib/shortcuts'
import { useAbilities } from './VideoList'
import { useVideoActions, videoActs } from './videoActions'
import { IconButton, PHONE_QUERY, cx, useCopyAllowed, useMediaQuery, useToast, useToastHost } from './ui'

/** One video in full size, with everything that can follow from it. */
export function VideoPlayer({ videos, id, onId, onClose }: { videos: Video[]; id: string; onId: (id: string) => void; onClose: () => void }) {
  const t = useT()
  const toast = useToast()
  const does = useVideoActions()
  const more = useAbilities()
  const mobile = useMediaQuery(PHONE_QUERY)
  const calm = useMediaQuery('(prefers-reduced-motion: reduce)')
  const copyAllowed = useCopyAllowed()
  const dialog = useRef<HTMLDialogElement>(null)
  const [info, setInfo] = useState(!mobile)
  const [broken, setBroken] = useState(false)
  // Windows does not move a file that is still playing
  const [going, setGoing] = useState(false)
  useToastHost(dialog, true)
  const at = videos.findIndex((v) => v.id === id)
  const video = videos[at]

  useEffect(() => setInfo(!mobile), [mobile])
  useEffect(() => setBroken(false), [id])
  useEffect(() => {
    const d = dialog.current
    if (d && !d.open) d.showModal()
    return () => {
      // back to the card this began at, or the one that was looked at last
      requestAnimationFrame(() => {
        if (document.activeElement && document.activeElement !== document.body) return
        document.querySelector<HTMLElement>(`[data-video-id="${CSS.escape(last.current)}"]`)?.focus({ preventScroll: true })
      })
    }
  }, [])
  const last = useRef(id)
  last.current = id

  const go = useCallback((by: number) => {
    const next = videos[at + by]
    if (next) onId(next.id)
  }, [videos, at, onId])
  const remove = useCallback(() => {
    if (!video) return
    const next = videos[at + 1] ?? videos[at - 1]
    setGoing(true)
    void does.remove(video).then((gone) => {
      setGoing(false)
      if (!gone) return
      if (next) onId(next.id)
      else onClose()
    })
  }, [video, videos, at, does, onId, onClose])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return
      // in the player itself the arrows go through the video, and a text field keeps its keys
      if ((e.target as HTMLElement | null)?.closest?.('video, textarea, input, [role="menu"]')) return
      const act = pressed(e, 'viewer.favorite') ? () => video && void does.change(video, { favorite: !video.favorite })
        : e.metaKey || e.ctrlKey || e.altKey ? null
        : ({ ArrowLeft: () => go(-1), ArrowRight: () => go(1), Backspace: remove, Delete: remove } as Record<string, () => void>)[e.key]
      if (!act) return
      e.preventDefault()
      act()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [go, remove, does, video])

  if (!video?.url) return null
  const rename = (value: string) => {
    const title = value.trim()
    if (title && title !== video.title) void does.change(video, { title })
  }
  const facts: [string, string][] = [
    [t('video.player.length'), duration(Math.round(video.duration * 10) / 10)],
    [t('video.player.size'), sizeLabel(video.width, video.height)],
    [t('video.player.made'), fullDate(video.finished_at ?? video.created_at)],
    ...(video.model_name ? [[t('video.player.model'), video.model_name] as [string, string]] : []),
    ...(video.seed != null ? [[t('video.player.seed'), String(video.seed)] as [string, string]] : []),
    ...(video.pictures ? [[t('video.player.pictures'), String(video.pictures)] as [string, string]] : []),
    ...((video.seconds ?? 0) >= 1 ? [[t('video.player.took'), duration(video.seconds! < 60 ? Math.round(video.seconds!) : video.seconds)] as [string, string]] : []),
    ...(video.bytes ? [[t('video.player.file'), formatBytes(video.bytes)] as [string, string]] : []),
  ]
  /** An action leads away from the player: to the field, the editor or the list. */
  const leave = (run: () => void) => () => { onClose(); run() }

  return (
    <dialog
      ref={dialog}
      className="viewer video-player"
      aria-label={t('video.player.label', { n: at + 1, total: videos.length })}
      tabIndex={-1}
      onCancel={(e) => {
        if (e.target !== e.currentTarget) return
        e.preventDefault()
        onClose()
      }}
    >
      <div className={cx('viewer__layout', info && 'has-info')}>
        <div className="viewer__stage">
          <div className="viewer__bar">
            <span className="viewer__count">{t('video.player.count', { n: at + 1, total: videos.length })}</span>
            <div className="viewer__bar-actions">
              {mobile && (
                <IconButton label={t(info ? 'video.player.hideDetails' : 'video.player.details')} aria-pressed={info} onClick={() => setInfo((v) => !v)} className="viewer__btn">
                  <Info width={20} height={20} strokeWidth={1.75} aria-hidden />
                </IconButton>
              )}
              <IconButton label={t('video.player.close')} onClick={onClose} className="viewer__btn">
                <X width={20} height={20} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </div>
          </div>
          <div className="video-player__frame">
            {broken ? (
              <p className="video-player__broken" role="status">{t('video.player.broken')}</p>
            ) : (
              <video key={`${video.id}${going}`} src={going ? undefined : video.url} poster={video.poster ?? undefined} controls autoPlay={!calm} loop={video.duration < 12} playsInline onError={() => !going && setBroken(true)} aria-label={video.title} style={{ aspectRatio: `${video.width || 16} / ${video.height || 9}` }} />
            )}
          </div>
          {!mobile && at > 0 && (
            <IconButton label={t('video.player.previous')} onClick={() => go(-1)} className="viewer__nav viewer__nav--prev">
              <ChevronLeft width={22} height={22} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
          {!mobile && at < videos.length - 1 && (
            <IconButton label={t('video.player.next')} onClick={() => go(1)} className="viewer__nav viewer__nav--next">
              <ChevronRight width={22} height={22} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
        </div>
        {info && (
          <section className="viewer__info" aria-label={t('video.player.about')}>
            <div className="viewer__info-head">
              <input
                key={video.id + video.title}
                className="video-player__name"
                aria-label={t('video.player.name')}
                title={t('video.act.rename')}
                maxLength={120}
                defaultValue={video.title}
                onBlur={(e) => rename(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') e.currentTarget.blur()
                  if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); e.currentTarget.value = video.title; e.currentTarget.blur() }
                }}
              />
              <IconButton label={t(video.favorite ? 'video.list.unfavorite' : 'video.list.favorite')} aria-pressed={video.favorite} className={cx('viewer__fav', video.favorite && 'is-on')} onClick={() => void does.change(video, { favorite: !video.favorite })}>
                <Star width={18} height={18} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </div>
            {video.note && <p className="video-player__note" role="note">{video.note}</p>}
            <div className="viewer__actions">
              <div className="viewer__actions-row" role="group" aria-label={t('video.player.actions')}>
                {videoActs(video, does, t, more).filter((a) => copyAllowed || !['download', 'cut'].includes(a.key)).map((a) => (
                  <button key={a.key} type="button" className="btn btn--secondary" onClick={a.key === 'download' ? a.run : leave(a.run)}>
                    {a.icon}
                    <span className="btn__text">{a.label}</span>
                  </button>
                ))}
                <button type="button" className="btn btn--secondary" onClick={remove}>
                  <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                  <span className="btn__text">{t('video.act.remove')}</span>
                </button>
              </div>
            </div>
            {video.prompt && (
              <div>
                <div className="viewer__label-row">
                  <h3 className="viewer__label">{t('video.player.description')}</h3>
                  {copyAllowed && (
                    <button type="button" className="link-btn" onClick={() => void navigator.clipboard.writeText(video.prompt).then(() => toast(t('video.player.copied')))}>{t('video.player.copy')}</button>
                  )}
                </div>
                <p className="viewer__prompt">{video.prompt}</p>
              </div>
            )}
            {video.start_url && (
              <figure className="video-player__first">
                <img src={video.start_url} alt="" loading="lazy" />
                <figcaption>{t('video.player.first')}</figcaption>
              </figure>
            )}
            <dl className="specs">
              {facts.map(([name, value]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
              {video.strength != null && video.start && (
                <div>
                  <dt>{t('video.more.strength')}</dt>
                  <dd>{strengthText(video.strength)}</dd>
                </div>
              )}
            </dl>
          </section>
        )}
      </div>
    </dialog>
  )
}
