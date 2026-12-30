import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { Check, Search, Upload, X } from 'lucide-react'
import { api, imageThumbUrl } from '../api/client'
import type { StudioImage } from '../api/types'
import { useT } from '../i18n'
import { errorText } from '../state/studio'
import { shortPrompt } from '../lib/format'
import { FilePicker } from './FileField'
import { PHOTO_ACCEPT } from './ImageExtras'
import { ErrorNote, IconButton, Spinner, cx, useToastHost } from './ui'

/** Pictures of the gallery to choose from, one or several in the order they are clicked, or files instead. */
export function PicturePick({ many, onTake, onFiles, onClose }: {
  many: boolean
  onTake: (images: StudioImage[]) => void
  onFiles: (files: File[]) => void
  onClose: () => void
}) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const files = useRef<HTMLInputElement>(null)
  const titleId = useId()
  const [query, setQuery] = useState('')
  const [asked, setAsked] = useState('')
  const [images, setImages] = useState<StudioImage[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [chosen, setChosen] = useState<StudioImage[]>([])
  const [again, setAgain] = useState(0)
  useToastHost(ref, true)

  // closed before it leaves the page: only then the focus goes back to where it was opened
  useLayoutEffect(() => {
    const d = ref.current
    if (d && !d.open) d.showModal()
    return () => d?.close()
  }, [])
  useEffect(() => {
    const wait = window.setTimeout(() => setAsked(query.trim()), 250)
    return () => window.clearTimeout(wait)
  }, [query])
  useEffect(() => {
    const stop = new AbortController()
    setLoading(true)
    setError(null)
    api.images(null, 60, { q: asked }, stop.signal)
      .then((page) => { setImages(page.images); setNext(page.next_cursor); setLoading(false) })
      .catch((err) => { if (!stop.signal.aborted) { setError(errorText(err)); setLoading(false) } })
    return () => stop.abort()
  }, [asked, again])

  const more = async () => {
    if (!next || loading) return
    setLoading(true)
    try {
      const page = await api.images(next, 60, { q: asked })
      setImages((all) => [...all, ...page.images.filter((img) => !all.some((x) => x.id === img.id))])
      setNext(page.next_cursor)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setLoading(false)
    }
  }
  const pick = (img: StudioImage) => {
    if (!many) return onTake([img])
    setChosen((all) => (all.some((x) => x.id === img.id) ? all.filter((x) => x.id !== img.id) : [...all, img]))
  }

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
          <h2 id={titleId} className="confirm__title">{t(many ? 'video.pick.titleMany' : 'video.pick.title')}</h2>
          <IconButton label={t('video.player.close')} onClick={onClose}>
            <X width={18} height={18} strokeWidth={1.75} aria-hidden />
          </IconButton>
        </header>
        <div className="picture-pick__tools">
          <div className="picture-pick__search">
            <Search width={15} height={15} strokeWidth={1.75} aria-hidden />
            <input type="search" className="input" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('video.pick.search')} aria-label={t('video.pick.search')} />
          </div>
          <button type="button" className="btn btn--secondary" onClick={() => files.current?.click()}>
            <Upload width={15} height={15} strokeWidth={1.75} aria-hidden />
            {t('video.pick.file')}
          </button>
          <FilePicker picker={files} accept={PHOTO_ACCEPT} multiple={many} onFiles={onFiles} />
        </div>
        <div className="picture-pick__list" aria-busy={loading}>
          {error ? (
            <ErrorNote onRetry={() => setAgain((n) => n + 1)}>{t('video.pick.failed')} {error}</ErrorNote>
          ) : !loading && images.length === 0 ? (
            <p className="picture-pick__none">{t(asked ? 'video.pick.nothing' : 'video.pick.empty')}</p>
          ) : (
            <ul className="picture-pick__grid">
              {images.map((img) => {
                const at = chosen.findIndex((x) => x.id === img.id)
                return (
                  <li key={img.id}>
                    <button
                      type="button"
                      className={cx('picture-pick__item', at >= 0 && 'is-on')}
                      aria-pressed={many ? at >= 0 : undefined}
                      aria-label={t('video.pick.picture', { name: [img.sheet, shortPrompt(img.beschreibung || img.prompt, 80)].filter(Boolean).join(', ') })}
                      title={shortPrompt(img.beschreibung || img.prompt, 80)}
                      onClick={() => pick(img)}
                    >
                      <img src={imageThumbUrl(img)} alt="" loading="lazy" decoding="async" />
                      {many && <span className="picture-pick__mark" aria-hidden>{at >= 0 ? at + 1 : <Check width={13} height={13} strokeWidth={2.25} />}</span>}
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
          {loading && <div className="picture-pick__wait"><Spinner size={18} label={t('common.state.loading')} /></div>}
          {next && !loading && !error && (
            <div className="feed__more">
              <button type="button" className="btn btn--secondary btn--sm" onClick={() => void more()}>{t('video.pick.more')}</button>
            </div>
          )}
        </div>
        {many && (
          <footer className="picture-pick__foot">
            <button type="button" className="btn btn--secondary" onClick={onClose}>{t('common.action.cancel')}</button>
            <button type="button" className="btn btn--primary" disabled={!chosen.length} onClick={() => onTake(chosen)}>
              {chosen.length ? t('video.pick.take', { count: chosen.length }) : t('video.pick.takeNone')}
            </button>
          </footer>
        )}
      </div>
    </dialog>
  )
}
