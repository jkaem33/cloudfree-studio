import { useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Images, Plus, Upload, X } from 'lucide-react'
import { useT } from '../i18n'
import { useAnnounce, IconButton, Spinner, cx } from './ui'

export interface FilmPicture {
  key: string
  /** Id of the gallery or `upload:<token>`; null while the file is being read. */
  id: string | null
  url: string
}

/** The pictures of a film in their order: drag them, or use the arrows at each picture. */
export function FilmStrip({ pictures, onChange, onGallery, onFiles }: {
  pictures: FilmPicture[]
  onChange: (pictures: FilmPicture[]) => void
  onGallery: () => void
  onFiles: () => void
}) {
  const t = useT()
  const announce = useAnnounce()
  const list = useRef<HTMLUListElement>(null)
  const [dragged, setDragged] = useState<string | null>(null)

  const move = (from: number, to: number) => {
    if (to < 0 || to >= pictures.length || from === to) return
    const next = [...pictures]
    next.splice(to, 0, ...next.splice(from, 1))
    onChange(next)
  }
  const step = (at: number, by: 1 | -1) => {
    move(at, at + by)
    announce(t('video.film.picture', { n: at + by + 1, total: pictures.length }))
    // the button moves along with its picture; at the end of the row it is gone, then the other arrow takes over
    requestAnimationFrame(() => {
      const card = list.current?.children[at + by]
      const [left, right] = card?.querySelectorAll<HTMLButtonElement>('.film-card__move') ?? []
      const same = by < 0 ? left : right
      ;(same && !same.disabled ? same : by < 0 ? right : left)?.focus()
    })
  }
  const remove = (at: number) => {
    onChange(pictures.filter((_, i) => i !== at))
    requestAnimationFrame(() => {
      const cards = list.current?.querySelectorAll<HTMLButtonElement>('.film-card__remove')
      ;(cards?.[Math.min(at, cards.length - 1)] ?? document.getElementById('film-add'))?.focus()
    })
  }

  if (!pictures.length)
    return (
      <div className="film-empty">
        <p className="film-empty__title">{t('video.film.empty')}</p>
        <p className="film-empty__note">{t('video.film.emptyNote')}</p>
        <div className="film-empty__ways">
          <button type="button" id="film-add" className="btn btn--secondary" onClick={onGallery}>
            <Images width={15} height={15} strokeWidth={1.75} aria-hidden />
            {t('video.film.fromGallery')}
          </button>
          <button type="button" className="btn btn--secondary" onClick={onFiles}>
            <Upload width={15} height={15} strokeWidth={1.75} aria-hidden />
            {t('video.film.fromFile')}
          </button>
        </div>
      </div>
    )
  return (
    <div className="film-strip">
      <ul ref={list} aria-label={t('video.film.pictures')}>
        {pictures.map((p, i) => (
          <li
            key={p.key}
            className={cx('film-card', dragged === p.key && 'is-dragged')}
            draggable
            onDragStart={(e) => {
              e.dataTransfer.effectAllowed = 'move'
              e.dataTransfer.setData('text/plain', p.key)
              setDragged(p.key)
            }}
            onDragEnd={() => setDragged(null)}
            onDragOver={(e) => {
              if (!dragged) return
              e.preventDefault()
              const from = pictures.findIndex((x) => x.key === dragged)
              if (from >= 0 && from !== i) move(from, i)
            }}
            onDrop={(e) => { if (dragged) e.preventDefault() }}
          >
            <img src={p.url} alt={t('video.film.picture', { n: i + 1, total: pictures.length })} draggable={false} loading="lazy" decoding="async" />
            {!p.id && <span className="film-card__wait"><Spinner size={16} label={t('video.start.reading')} /></span>}
            <span className="film-card__n" aria-hidden>{i + 1}</span>
            <IconButton label={t('video.film.remove', { n: i + 1 })} size="sm" className="film-card__remove" onClick={() => remove(i)}>
              <X width={13} height={13} strokeWidth={2} aria-hidden />
            </IconButton>
            {pictures.length > 1 && (
              <span className="film-card__moves">
                <IconButton label={t('video.film.left', { n: i + 1 })} size="sm" className="film-card__move" disabled={i === 0} onClick={() => step(i, -1)}>
                  <ChevronLeft width={14} height={14} strokeWidth={2} aria-hidden />
                </IconButton>
                <IconButton label={t('video.film.right', { n: i + 1 })} size="sm" className="film-card__move" disabled={i === pictures.length - 1} onClick={() => step(i, 1)}>
                  <ChevronRight width={14} height={14} strokeWidth={2} aria-hidden />
                </IconButton>
              </span>
            )}
          </li>
        ))}
        <li className="film-add">
          <button type="button" id="film-add" onClick={onGallery}>
            <Plus width={18} height={18} strokeWidth={1.75} aria-hidden />
            {t('video.film.add')}
          </button>
        </li>
      </ul>
      {pictures.length > 1 && (
        <button type="button" className="link-btn link-btn--muted film-strip__clear" onClick={() => onChange([])}>{t('video.film.clear')}</button>
      )}
    </div>
  )
}
