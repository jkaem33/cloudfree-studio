import { useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Check, Search, X } from 'lucide-react'
import type { Video } from '../api/videos'
import { useT } from '../i18n'
import { clock } from '../lib/format'
import { findVideos } from '../lib/videoSearch'
import { useVideos } from '../state/videos'
import { IconButton, cx, useToastHost } from './ui'

/** Videos of the video area to choose from, in the order they are clicked. */
export function VideoPick({ most, onTake, onClose }: { most: number; onTake: (videos: Video[]) => void; onClose: () => void }) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const all = useVideos((s) => s.videos)
  const [query, setQuery] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const videos = useMemo(() => findVideos(all.filter((v) => v.state === 'done' && v.url), query), [all, query])
  useToastHost(ref, true)
  // closed before it leaves the page and before anything runs: only then the focus goes back to where it was opened
  useLayoutEffect(() => {
    const d = ref.current
    if (d && !d.open) d.showModal()
    return () => d?.close()
  }, [])
  const taken = chosen.map((id) => all.find((v) => v.id === id)).filter((v) => !!v)
  return (
    <dialog
      ref={ref}
      className="confirm picture-pick"
      aria-labelledby={titleId}
      onCancel={(e) => {
        if (e.target !== e.currentTarget) return
        e.preventDefault()
        onClose()
      }}
      onClick={(e) => { if (e.target === ref.current) onClose() }}
    >
      <div className="picture-pick__box">
        <header className="picture-pick__head">
          <h2 id={titleId} className="confirm__title">{t('video.pick.titleVideos', { count: most })}</h2>
          <IconButton label={t('video.player.close')} onClick={onClose}>
            <X width={18} height={18} strokeWidth={1.75} aria-hidden />
          </IconButton>
        </header>
        <div className="picture-pick__tools">
          <div className="picture-pick__search">
            <Search width={15} height={15} strokeWidth={1.75} aria-hidden />
            <input type="search" className="input" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('video.list.search')} aria-label={t('video.list.search')} />
          </div>
        </div>
        <div className="picture-pick__list">
          {!videos.length ? <p className="picture-pick__none">{t('video.pick.nothing')}</p> : (
            <ul className="picture-pick__grid picture-pick__grid--videos">
              {videos.map((video) => {
                const at = chosen.indexOf(video.id)
                return (
                  <li key={video.id}>
                    <button
                      type="button"
                      className={cx('picture-pick__item', at >= 0 && 'is-on')}
                      aria-pressed={at >= 0}
                      aria-label={`${video.title}, ${clock(video.duration)}`}
                      title={video.title}
                      disabled={at < 0 && most > 1 && chosen.length >= most}
                      onClick={() => setChosen((ids) => (at >= 0 ? ids.filter((id) => id !== video.id) : most === 1 ? [video.id] : [...ids, video.id]))}
                    >
                      {video.poster ? <img src={video.poster} alt="" loading="lazy" decoding="async" /> : <video src={video.url!} preload="metadata" muted playsInline tabIndex={-1} aria-hidden />}
                      <span className="picture-pick__mark" aria-hidden>{at >= 0 && most > 1 ? at + 1 : <Check width={13} height={13} strokeWidth={2.25} />}</span>
                    </button>
                    <span className="picture-pick__name">{video.title} · {clock(video.duration)}</span>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
        <footer className="picture-pick__foot">
          <button type="button" className="btn btn--secondary" onClick={onClose}>{t('common.action.cancel')}</button>
          <button type="button" className="btn btn--primary" disabled={!taken.length} onClick={() => { ref.current?.close(); onTake(taken) }}>
            {taken.length ? t('video.pick.takeVideos', { count: taken.length }) : t('video.pick.takeNoVideo', { count: most })}
          </button>
        </footer>
      </div>
    </dialog>
  )
}
