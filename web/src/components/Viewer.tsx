import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { Check, ChevronLeft, ChevronRight, Copy, Download, ImageOff, Info, Maximize2, PencilLine, Sparkles, Trash2, X } from 'lucide-react'
import type { StudioImage } from '../api/types'
import { imageSeconds, imageThumbUrl, imageUrl } from '../api/client'
import { FinalDeclined, errorText, useStudio } from '../state/studio'
import { MODEL_LABEL, PRESET_LABEL, duration, engineLabel, fullDate, integer, shortPrompt } from '../lib/format'
import { ConfirmDialog, ErrorNote, IconButton, PHONE_QUERY, Spinner, copyText, cx, useMediaQuery, useToast, useToastHost } from './ui'

interface Props {
  list: StudioImage[]
  index: number
  onIndex: (i: number) => void
  onClose: () => void
  onUsePrompt: (img: StudioImage) => void
  /** Open another image (e.g. the Final made from this draft). */
  onOpenImage: (img: StudioImage) => void
  /** Where the picture was in the feed when it was opened: the viewer grows out of it. */
  from?: DOMRect | null
}

const EASE = 'cubic-bezier(0.16, 1, 0.3, 1)'
const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

/** Transform that maps the box `to` onto the box `from` (both in viewport coordinates). */
function invert(from: DOMRect, to: DOMRect) {
  const s = from.width / to.width
  return `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${s})`
}

/** The feed tile of an image, if it is on screen right now. */
function tileRect(id: string): DOMRect | null {
  const el = document.querySelector<HTMLElement>(`[data-image-id="${CSS.escape(id)}"] img`)
  if (!el) return null
  const r = el.getBoundingClientRect()
  const feed = el.closest('.feed-scroll')?.getBoundingClientRect()
  if (!feed || r.bottom < feed.top || r.top > feed.bottom || r.width === 0) return null
  return r
}

export function Viewer({ list, index, onIndex, onClose, onUsePrompt, onOpenImage, from }: Props) {
  const { finalFromImage, deleteImage, jobs, gallery, status } = useStudio()
  const toast = useToast()
  const dialog = useRef<HTMLDialogElement>(null)
  const frame = useRef<HTMLDivElement>(null)
  const pic = useRef<HTMLDivElement>(null)
  const full = useRef<HTMLImageElement>(null)
  const sheet = useRef<HTMLElement>(null)
  const mobile = useMediaQuery(PHONE_QUERY)
  const [infoOpen, setInfoOpen] = useState(!mobile)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [finalBusy, setFinalBusy] = useState(false)
  const [finalSheet, setFinalSheet] = useState<string | null>(null)
  const [finalError, setFinalError] = useState<string | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [copied, setCopied] = useState<'prompt' | 'negative' | 'seed' | null>(null)
  const [loaded, setLoaded] = useState(false)
  /** The image file is gone (moved away, never written): say so instead of spinning forever. */
  const [failed, setFailed] = useState(false)
  const [promptOpen, setPromptOpen] = useState(false)
  const [closing, setClosing] = useState<'fly' | 'fade' | null>(null)
  /** The last step came from a swipe: the new picture slides in from this side. */
  const enterFrom = useRef<number>(0)
  const outAnim = useRef<Animation | null>(null)
  const img = list[index]
  // toasts render inside this modal while it is open (otherwise they sit behind it)
  useToastHost(dialog)

  // open: the dialog takes focus itself, so no button wears a focus ring on the first frame
  useLayoutEffect(() => {
    const prev = document.activeElement as HTMLElement | null
    const d = dialog.current
    if (d && !d.open) d.showModal()
    d?.focus()
    // grow out of the tile that was clicked
    const p = pic.current
    if (p && !reduceMotion()) {
      const to = p.getBoundingClientRect()
      if (from && to.width > 0) {
        p.animate([{ transform: invert(from, to), borderRadius: '12px' }, { transform: 'none', borderRadius: '6px' }], {
          duration: 320,
          easing: EASE,
        })
      } else {
        p.animate([{ opacity: 0, transform: 'scale(0.98)' }, { opacity: 1, transform: 'none' }], { duration: 220, easing: EASE })
      }
    }
    return () => prev?.focus?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const close = useCallback(() => {
    if (closing) return
    const p = pic.current
    if (!p || reduceMotion() || !img) {
      onClose()
      return
    }
    const back = tileRect(img.id)
    const to = p.getBoundingClientRect()
    setClosing(back && to.width > 0 ? 'fly' : 'fade')
    if (back && to.width > 0) {
      p.animate([{ transform: 'none' }, { transform: invert(back, to), borderRadius: '12px' }], {
        duration: 260,
        easing: EASE,
        fill: 'forwards',
      })
      window.setTimeout(onClose, 240)
    } else {
      window.setTimeout(onClose, 150)
    }
  }, [closing, img, onClose])

  useEffect(() => {
    setFinalSheet(null)
    setFinalError(null)
    setFailed(false)
    setPromptOpen(false)
  }, [img?.id])

  // a cached picture shows at once; a new one fades in over its own preview
  useLayoutEffect(() => {
    setLoaded(!!full.current?.complete && (full.current?.naturalWidth ?? 0) > 0)
    const dir = enterFrom.current
    enterFrom.current = 0
    outAnim.current?.cancel()
    outAnim.current = null
    const f = frame.current
    if (dir && f && !reduceMotion()) {
      f.animate(
        [
          { transform: `translateX(${dir * 24}%)`, opacity: 0 },
          { transform: 'none', opacity: 1 },
        ],
        { duration: 260, easing: EASE },
      )
    }
  }, [img?.id])

  // neighbours load in the background, so the next step is instant
  useEffect(() => {
    for (const i of [index - 1, index + 1]) {
      const n = list[i]
      if (n) new Image().src = imageUrl(n)
    }
  }, [index, list])

  useEffect(() => {
    setInfoOpen(!mobile)
  }, [mobile])

  useEffect(() => {
    if (!img && list.length > 0) onIndex(Math.min(index, list.length - 1))
    if (list.length === 0) onClose()
  }, [img, list.length, index, onIndex, onClose])

  const go = (delta: number) => {
    const next = index + delta
    if (next >= 0 && next < list.length) onIndex(next)
  }

  // Arrow keys on the document, not on the dialog: after a button in the dialog gets
  // disabled (e.g. "Als Final rechnen"), focus falls back to <body> and a dialog-level
  // handler would never see the key again. Keyboard steps are instant (frequent action).
  useEffect(() => {
    if (confirmDelete) return
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return
      if ((e.target as HTMLElement | null)?.closest?.('textarea, input, select')) return
      const delta = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0
      if (!delta) return
      const next = index + delta
      e.preventDefault()
      if (next >= 0 && next < list.length) onIndex(next)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [confirmDelete, index, list.length, onIndex])

  /* ---------- swipe: sideways steps through the images, down closes (phone) ---------- */

  type Drag = { id: number; x: number; y: number; axis: 'x' | 'y' | null; dx: number; dy: number; hist: { t: number; x: number; y: number }[] }
  const drag = useRef<Drag | null>(null)
  const pointers = useRef(new Set<number>())
  const zoomed = () => (window.visualViewport?.scale ?? 1) > 1.01

  const settle = (el: HTMLElement) => {
    const current = getComputedStyle(el).transform
    el.style.transform = ''
    if (current && current !== 'none' && !reduceMotion())
      el.animate([{ transform: current }, { transform: 'none' }], { duration: 220, easing: EASE })
  }
  const velocity = (d: Drag) => {
    const h = d.hist
    const last = h[h.length - 1]
    const first = h.find((p) => last.t - p.t < 100) ?? h[0]
    const dt = Math.max(1, last.t - first.t)
    return { vx: (last.x - first.x) / dt, vy: (last.y - first.y) / dt }
  }

  const onPointerDown = (e: React.PointerEvent) => {
    pointers.current.add(e.pointerId)
    if (pointers.current.size > 1 || zoomed()) {
      drag.current = null
      if (frame.current) settle(frame.current)
      return
    }
    if (e.button !== 0 || (e.target as HTMLElement).closest('button')) return
    drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, axis: null, dx: 0, dy: 0, hist: [{ t: e.timeStamp, x: e.clientX, y: e.clientY }] }
  }
  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current
    const f = frame.current
    if (!d || d.id !== e.pointerId || !f) return
    if (pointers.current.size > 1 || zoomed()) {
      drag.current = null
      settle(f)
      return
    }
    d.dx = e.clientX - d.x
    d.dy = e.clientY - d.y
    d.hist.push({ t: e.timeStamp, x: e.clientX, y: e.clientY })
    if (d.hist.length > 8) d.hist.shift()
    if (!d.axis && Math.hypot(d.dx, d.dy) > 8) {
      d.axis = Math.abs(d.dx) >= Math.abs(d.dy) ? 'x' : mobile && d.dy > 0 ? 'y' : null
      if (d.axis) (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
      else drag.current = null
    }
    if (d.axis === 'x') {
      const edge = (d.dx > 0 && index === 0) || (d.dx < 0 && index === list.length - 1)
      f.style.transform = `translateX(${edge ? d.dx * 0.3 : d.dx}px)`
    } else if (d.axis === 'y') {
      const dy = Math.max(0, d.dy)
      f.style.transform = `translateY(${dy}px) scale(${1 - dy / 2000})`
    }
  }
  const onPointerUp = (e: React.PointerEvent) => {
    pointers.current.delete(e.pointerId)
    const d = drag.current
    drag.current = null
    const f = frame.current
    if (!d || d.id !== e.pointerId || !f || !d.axis) return
    const { vx, vy } = velocity(d)
    if (d.axis === 'y') {
      if (d.dy > 100 || vy > 0.5) close()
      else settle(f)
      return
    }
    const dir = d.dx < 0 || (Math.abs(d.dx) < 60 && vx < 0) ? 1 : -1
    const commit = (Math.abs(d.dx) > 60 || Math.abs(vx) > 0.35) && index + dir >= 0 && index + dir < list.length
    if (!commit) {
      settle(f)
      return
    }
    const current = getComputedStyle(f).transform
    if (reduceMotion()) {
      f.style.transform = ''
      go(dir)
      return
    }
    const out = f.animate([{ transform: current }, { transform: `translateX(${-dir * 100}%)`, opacity: 0 }], {
      duration: 200,
      easing: EASE,
      fill: 'forwards',
    })
    outAnim.current = out
    f.style.transform = ''
    out.onfinish = () => {
      enterFrom.current = dir
      go(dir)
    }
  }

  /* ---------- phone: drag the details sheet down to hide it ---------- */
  const sheetDrag = useRef<{ id: number; y: number; t: number; dy: number } | null>(null)
  const onSheetDown = (e: React.PointerEvent) => {
    if (!mobile) return
    sheetDrag.current = { id: e.pointerId, y: e.clientY, t: e.timeStamp, dy: 0 }
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  }
  const onSheetMove = (e: React.PointerEvent) => {
    const d = sheetDrag.current
    if (!d || d.id !== e.pointerId || !sheet.current) return
    d.dy = Math.max(0, e.clientY - d.y)
    sheet.current.style.transform = `translateY(${d.dy}px)`
  }
  const onSheetUp = (e: React.PointerEvent) => {
    const d = sheetDrag.current
    sheetDrag.current = null
    const el = sheet.current
    if (!d || d.id !== e.pointerId || !el) return
    const v = d.dy / Math.max(1, e.timeStamp - d.t)
    if (d.dy > 80 || v > 0.5) {
      el.style.transform = ''
      setInfoOpen(false)
    } else settle(el)
  }

  if (!img) return null
  const secs = imageSeconds(img)
  const existingFinal = img.job_id
    ? jobs.find(
        (t) =>
          t.job.parent_id === img.job_id && t.job.preset === 'final' && t.job.state !== 'abgebrochen' && t.job.state !== 'fehler',
      )?.job.sheet
    : undefined
  // the Final requested here was cancelled or failed (e.g. from another device): offer it again
  const requestedGone =
    finalSheet != null &&
    jobs.some((t) => t.job.sheet === finalSheet && (t.job.state === 'abgebrochen' || t.job.state === 'fehler'))
  const finalLabel = (requestedGone ? null : finalSheet) ?? existingFinal ?? null
  // older drafts: the job list holds only the last 20 jobs, the gallery knows the Final
  const finalImage = img.job_id ? gallery.images.find((i) => i.parent_id === img.job_id && i.preset === 'final') : undefined
  const engine = engineLabel(img.engine, img.engine_label)

  // "3 von 123.456" while only the first pages are loaded: the whole gallery counts, not the loaded part
  const wholeGallery = list.length === gallery.images.length && list.length > 1
  const total = wholeGallery ? (gallery.total ?? status?.images_total ?? null) : null
  const ofText =
    total != null && total >= list.length ? integer(total) : gallery.nextCursor && list.length > 1 ? `${integer(list.length)}+` : integer(list.length)
  const longPrompt = img.prompt.length > 420 || img.prompt.split('\n').length > 8

  const doCopy = async (what: 'prompt' | 'negative' | 'seed', text: string) => {
    if (await copyText(text)) {
      setCopied(what)
      window.setTimeout(() => setCopied(null), 1500)
    }
  }

  return (
    <dialog
      ref={dialog}
      className={cx('viewer', closing && 'is-closing', closing && `is-closing--${closing}`)}
      aria-label={`Bild ${index + 1} von ${ofText}`}
      tabIndex={-1}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
    >
      <div className={cx('viewer__layout', infoOpen && 'has-info')}>
        <div
          className="viewer__stage"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
        >
          <div className="viewer__bar">
            <span className="viewer__count">
              {integer(index + 1)} von {ofText}
            </span>
            <div className="viewer__bar-actions">
              {mobile && (
                <IconButton
                  label={infoOpen ? 'Details ausblenden' : 'Details anzeigen'}
                  aria-pressed={infoOpen}
                  onClick={() => setInfoOpen((v) => !v)}
                  className="viewer__btn"
                >
                  <Info width={20} height={20} strokeWidth={1.75} aria-hidden />
                </IconButton>
              )}
              <IconButton label="Schließen (Esc)" onClick={close} className="viewer__btn">
                <X width={20} height={20} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </div>
          </div>

          <div className="viewer__frame" ref={frame}>
            <div
              className="viewer__pic"
              ref={pic}
              style={{ '--ar': img.width / img.height } as CSSProperties}
            >
              {/* the grid's preview is already decoded: it stands in until the full PNG is there */}
              {!failed && (
                <img
                  key={`t-${img.id}`}
                  src={imageThumbUrl(img)}
                  alt=""
                  className="viewer__thumb"
                  draggable={false}
                  aria-hidden
                  onError={(e) => {
                    e.currentTarget.style.visibility = 'hidden'
                  }}
                />
              )}
              {!failed && (
                <img
                  key={img.id}
                  ref={full}
                  src={imageUrl(img)}
                  alt={shortPrompt(img.prompt, 140)}
                  className={cx('viewer__img', loaded && 'is-loaded')}
                  onLoad={() => setLoaded(true)}
                  onError={() => setFailed(true)}
                  draggable={false}
                />
              )}
              {failed ? (
                <div className="viewer__missing" role="status">
                  <ImageOff width={22} height={22} strokeWidth={1.75} aria-hidden />
                  <p className="viewer__missing-title">Bilddatei fehlt</p>
                  <p className="viewer__missing-file">{img.file ?? img.filename ?? img.id}</p>
                </div>
              ) : (
                !loaded && <Spinner size={18} label="Bild wird geladen" />
              )}
            </div>
          </div>

          {!mobile && index > 0 && (
            <IconButton label="Vorheriges Bild (←)" onClick={() => go(-1)} className="viewer__nav viewer__nav--prev">
              <ChevronLeft width={22} height={22} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
          {!mobile && index < list.length - 1 && (
            <IconButton label="Nächstes Bild (→)" onClick={() => go(1)} className="viewer__nav viewer__nav--next">
              <ChevronRight width={22} height={22} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
        </div>

        {infoOpen && (
          <section className="viewer__info" aria-label="Bilddetails" ref={sheet}>
            {mobile && (
              <div
                className="viewer__handle"
                onPointerDown={onSheetDown}
                onPointerMove={onSheetMove}
                onPointerUp={onSheetUp}
                onPointerCancel={onSheetUp}
                aria-hidden
              />
            )}
            <div className="viewer__info-head">
              <h2 className="viewer__title">{img.sheet ?? 'Bild'}</h2>
              <span className={cx('tag', img.preset === 'final' && 'tag--final')}>{PRESET_LABEL[img.preset] ?? img.preset}</span>
            </div>

            <div className="viewer__block">
              <div className="viewer__label-row">
                <span className="viewer__label">Prompt</span>
                <button type="button" className="link-btn" onClick={() => doCopy('prompt', img.prompt)}>
                  {copied === 'prompt' ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
                  {copied === 'prompt' ? 'Kopiert' : 'Kopieren'}
                </button>
              </div>
              <p className={cx('viewer__prompt', longPrompt && !promptOpen && 'is-clamped')}>{img.prompt}</p>
              {longPrompt && (
                <button
                  type="button"
                  className="link-btn link-btn--muted viewer__more"
                  aria-expanded={promptOpen}
                  onClick={() => setPromptOpen((o) => !o)}
                >
                  {promptOpen ? 'Weniger anzeigen' : 'Mehr anzeigen'}
                </button>
              )}
              {img.negative_prompt && (
                <>
                  <div className="viewer__label-row viewer__label-row--neg">
                    <span className="viewer__label">Negativ-Prompt</span>
                    <button type="button" className="link-btn" onClick={() => doCopy('negative', img.negative_prompt ?? '')}>
                      {copied === 'negative' ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
                      {copied === 'negative' ? 'Kopiert' : 'Kopieren'}
                    </button>
                  </div>
                  <p className="viewer__prompt viewer__prompt--neg is-clamped">{img.negative_prompt}</p>
                </>
              )}
            </div>

            <dl className="specs">
              <div>
                <dt>Seed</dt>
                <dd>
                  <button type="button" className="specs__copy" onClick={() => doCopy('seed', String(img.seed))} title="Seed kopieren">
                    {img.seed}
                    {copied === 'seed' ? <Check width={12} height={12} aria-hidden /> : <Copy width={12} height={12} aria-hidden />}
                  </button>
                </dd>
              </div>
              <div>
                <dt>Größe</dt>
                <dd>
                  {img.width} × {img.height}
                </dd>
              </div>
              <div>
                <dt>Qualität</dt>
                <dd>
                  {PRESET_LABEL[img.preset] ?? img.preset}
                  {img.steps ? <span className="specs__sub"> · {img.steps} Schritte</span> : null}
                </dd>
              </div>
              <div>
                <dt>Dauer</dt>
                <dd>{duration(secs)}</dd>
              </div>
              <div className="specs__wide">
                <dt>Modell</dt>
                <dd>{img.model_name || MODEL_LABEL[img.preset] || '–'}</dd>
              </div>
              {engine && (
                <div className="specs__wide">
                  <dt>Engine</dt>
                  <dd>{engine}</dd>
                </div>
              )}
              <div className="specs__wide">
                <dt>Erstellt</dt>
                <dd>{fullDate(img.created_at)}</dd>
              </div>
            </dl>

            <div className="viewer__actions">
              {img.preset === 'entwurf' &&
                (finalImage ? (
                  <button type="button" className="btn btn--primary btn--block" onClick={() => onOpenImage(finalImage)}>
                    <Maximize2 width={16} height={16} strokeWidth={1.75} aria-hidden />
                    Final {finalImage.sheet ?? ''} ansehen
                  </button>
                ) : (
                  <button
                    type="button"
                    className="btn btn--primary btn--block"
                    disabled={finalBusy || !!finalLabel}
                    onClick={async () => {
                      setFinalBusy(true)
                      setFinalError(null)
                      try {
                        const job = await finalFromImage(img)
                        setFinalSheet(job.sheet)
                        toast(
                          job.spaeter
                            ? `${job.sheet} · Final für später vorgemerkt`
                            : `${job.sheet} · Final in der Warteschlange`,
                        )
                      } catch (err) {
                        if (!(err instanceof FinalDeclined)) setFinalError(`Final konnte nicht starten: ${errorText(err)}`)
                      } finally {
                        setFinalBusy(false)
                      }
                    }}
                  >
                    {finalBusy ? (
                      <Spinner size={15} />
                    ) : finalLabel ? (
                      <Check width={16} height={16} aria-hidden />
                    ) : (
                      <Sparkles width={16} height={16} strokeWidth={1.75} aria-hidden />
                    )}
                    {finalLabel ? `Final ${finalLabel} ist beauftragt` : 'Als Final rechnen'}
                  </button>
                ))}
              {finalError && <ErrorNote>{finalError}</ErrorNote>}
              <div className="viewer__actions-row">
                <button type="button" className="btn btn--secondary" onClick={() => onUsePrompt(img)}>
                  <PencilLine width={15} height={15} strokeWidth={1.75} aria-hidden />
                  Prompt übernehmen
                </button>
                <a className="btn btn--secondary" href={imageUrl(img)} download={img.file ?? img.filename ?? `${img.sheet ?? img.id}.png`}>
                  <Download width={15} height={15} strokeWidth={1.75} aria-hidden />
                  Herunterladen
                </a>
              </div>
              <button type="button" className="btn btn--ghost-danger btn--block" onClick={() => setConfirmDelete(true)}>
                <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                In den Papierkorb …
              </button>
            </div>
          </section>
        )}
      </div>

      <ConfirmDialog
        open={confirmDelete}
        title="Bild in den Papierkorb legen?"
        confirmLabel="In den Papierkorb"
        danger
        busy={deleting}
        error={deleteError}
        onCancel={() => {
          setConfirmDelete(false)
          setDeleteError(null)
        }}
        onConfirm={async () => {
          setDeleting(true)
          setDeleteError(null)
          try {
            await deleteImage(img.id)
            setConfirmDelete(false)
            toast(`${img.sheet ?? 'Bild'} liegt im Papierkorb`)
          } catch (err) {
            // the dialog stays open and shows why
            setDeleteError(`Löschen fehlgeschlagen: ${errorText(err)}`)
          } finally {
            setDeleting(false)
          }
        }}
      >
        Das Bild wird nach medien/papierkorb verschoben und verschwindet aus der Galerie. Die Datei bleibt dort erhalten.
      </ConfirmDialog>
    </dialog>
  )
}
