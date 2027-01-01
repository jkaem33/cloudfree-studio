import { useCallback, useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { Brush, ChevronDown, Download, Eraser, Maximize, Undo2, WandSparkles, X } from 'lucide-react'
import { downloadUrl, imagesZipUrl } from '../api/client'
import type { StudioImage } from '../api/types'
import { errorText, useStudio } from '../state/studio'
import { approx, expectedChange, expectedKind, shrinksWhenChanged, shrinksWithMoreAround } from '../lib/format'
import { editModel } from '../lib/models'
import { downloadLink } from '../lib/chatExport'
import { useModelList } from '../state/models'
import { GetModel } from './GetModel'
import { MenuButton } from './ChatExtras'
import { ErrorNote, IconButton, Spinner, modKey, useToast } from './ui'
import { getLang, useT } from '../i18n'
import { englishFieldProps } from '../lib/promptTools'
import { drawStroke, maskBlob, maskSize, type Change, type Stroke, type Where } from '../lib/changeDraft'
import { upscaleProblem } from '../lib/platform'

/* ---------- download (with or without metadata) and upscale ---------- */

/** More do not fit in the address of the ZIP (export.py). */
const ZIP_IMAGES = 2000

/** One picture as it is, several as a ZIP. */
export function useDownloadImages() {
  const t = useT()
  const toast = useToast()
  return (ids: string[], details: boolean) => {
    if (ids.length > ZIP_IMAGES) toast(t('image.tools.download.tooMany', { max: ZIP_IMAGES, count: ids.length }), 'error')
    else downloadLink(ids.length > 1 ? imagesZipUrl(ids, details, getLang()) : downloadUrl({ id: ids[0] }, details))
  }
}

/** Upward from the bar of the chosen pictures (`className`), down in the viewer. */
export function DownloadMenu({ ids, className }: { ids: string[]; className?: string }) {
  const t = useT()
  const download = useDownloadImages()
  const go = (details: boolean) => download(ids, details)
  return (
    <MenuButton
      label={t('image.tools.download.label')}
      title={t(ids.length > 1 ? 'image.tools.download.titleMany' : 'image.tools.download.title')}
      className={className ?? 'btn btn--secondary'}
      placement={className ? 'up' : 'down'}
      items={[
        {
          key: 'mit',
          label: t('image.tools.download.withMeta'),
          hint: t('image.tools.download.withMetaHint'),
          icon: <Download width={15} height={15} strokeWidth={1.75} aria-hidden />,
          onSelect: () => go(true),
        },
        {
          key: 'ohne',
          label: t('image.tools.download.withoutMeta'),
          hint: t('image.tools.download.withoutMetaHint'),
          icon: <Download width={15} height={15} strokeWidth={1.75} aria-hidden />,
          onSelect: () => go(false),
        },
      ]}
    >
      <Download width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span className="btn__text">{t('image.tools.download.label')}</span>
      <ChevronDown width={14} height={14} aria-hidden className="btn__chev" />
    </MenuButton>
  )
}

export function UpscaleMenu({ img }: { img: StudioImage }) {
  const t = useT()
  const { upscaleImage, status } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const run = async (f: 2 | 4) => {
    setBusy(true)
    try {
      const job = await upscaleImage(img, f)
      toast(t('image.tools.upscale.queued', { sheet: job.sheet, factor: f }))
    } catch (err) {
      toast(t('image.tools.upscale.failed', { error: errorText(err) }), 'error')
    } finally {
      setBusy(false)
    }
  }
  const est = (f: 2 | 4) => approx(expectedKind(f === 2 ? 'hochskalieren-x2' : 'hochskalieren-x4', img.width, img.height, status))
  const tooBig = (f: number) => Math.max(img.width, img.height) * f > 6144
  // the upscaling model or engine is not there (Windows/Linux before the download): say why
  const missing = (f: 2 | 4) => upscaleProblem(status?.features, f)
  return (
    <MenuButton
      label={t('image.tools.upscale.label')}
      title={t('image.tools.upscale.title')}
      className="btn btn--secondary"
      disabled={busy}
      items={[
        {
          key: '2',
          label: `2× · ${img.width * 2} × ${img.height * 2}`,
          hint: missing(2) ?? (tooBig(2) ? t('image.tools.upscale.tooBig') : `~${est(2)}`),
          icon: <Maximize width={15} height={15} strokeWidth={1.75} aria-hidden />,
          disabled: tooBig(2) || !!missing(2),
          onSelect: () => run(2),
        },
        {
          key: '4',
          label: `4× · ${img.width * 4} × ${img.height * 4}`,
          hint: missing(4) ?? (tooBig(4) ? t('image.tools.upscale.tooBig') : `~${est(4)}`),
          icon: <Maximize width={15} height={15} strokeWidth={1.75} aria-hidden />,
          disabled: tooBig(4) || !!missing(4),
          onSelect: () => run(4),
        },
      ]}
    >
      {busy ? <Spinner size={14} /> : <Maximize width={15} height={15} strokeWidth={1.75} aria-hidden />}
      <span className="btn__text">{t('image.tools.upscale.label')}</span>
      <ChevronDown width={14} height={14} aria-hidden className="btn__chev" />
    </MenuButton>
  )
}

/* ---------- "Change …": instruction, optionally only inside a painted mask ---------- */

/**
 * Painting layer over the picture. Strokes show as soft orange (--accent-2) and are kept with the
 * picture (changeDraft.ts). Pointer events stay here (no swipe).
 */
export function MaskCanvas({ width, height, brush, strokes, onStroke, onUndo }: {
  width: number
  height: number
  brush: number
  strokes: Stroke[]
  onStroke: (stroke: Stroke) => void
  onUndo?: () => void
}) {
  const t = useT()
  const canvas = useRef<HTMLCanvasElement>(null)
  /** The stroke under the pointer. */
  const line = useRef<Stroke | null>(null)
  const size = maskSize(width, height)
  const paint = useCallback((stroke: Stroke, from = 0) => {
    const c = canvas.current
    const ctx = c?.getContext('2d')
    if (!c || !ctx) return
    // the colour only shows on screen (orange from the CSS)
    ctx.strokeStyle = getComputedStyle(c).color
    drawStroke(ctx, stroke, size.scale, from)
  }, [size.scale])
  useLayoutEffect(() => {
    const c = canvas.current
    c?.getContext('2d')?.clearRect(0, 0, c.width, c.height)
    for (const stroke of strokes) paint(stroke)
  }, [strokes, paint, size.width, size.height])
  // ⌘Z / Ctrl+Z takes back a stroke while painting (text fields keep their own undo)
  const undo = useEffectEvent((e: KeyboardEvent) => {
    if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== 'z') return
    if ((e.target as HTMLElement | null)?.closest?.('textarea, input')) return
    if (!onUndo) return
    e.preventDefault()
    if (!line.current) onUndo()
  })
  useEffect(() => {
    document.addEventListener('keydown', undo)
    return () => document.removeEventListener('keydown', undo)
  }, [])
  const point = (e: React.PointerEvent) => {
    const r = canvas.current!.getBoundingClientRect()
    return { x: Math.round(((e.clientX - r.left) / r.width) * width), y: Math.round(((e.clientY - r.top) / r.height) * height), scale: width / r.width }
  }
  const finish = () => {
    const done = line.current
    line.current = null
    if (done) onStroke(done)
  }
  return (
    <canvas
      ref={canvas}
      width={size.width}
      height={size.height}
      className="mask-canvas"
      style={{ '--brush': `${brush}px` } as CSSProperties}
      aria-label={t('image.tools.mask.label')}
      role="img"
      onPointerDown={(e) => {
        if (e.button !== 0) return
        e.stopPropagation()
        if (!e.isPrimary) return
        e.currentTarget.setPointerCapture(e.pointerId)
        const p = point(e)
        line.current = { width: Math.round(brush * p.scale), points: [p.x, p.y] }
        paint(line.current)
      }}
      onPointerMove={(e) => {
        e.stopPropagation()
        const { points } = line.current ?? {}
        if (!points || !e.isPrimary) return
        const p = point(e)
        const [x, y] = points.slice(-2)
        // finer than a pixel of the screen only makes the stroke long
        if (Math.hypot(p.x - x, p.y - y) < Math.max(1, p.scale)) return
        points.push(p.x, p.y)
        paint(line.current!, points.length - 4)
      }}
      onPointerUp={(e) => {
        e.stopPropagation()
        if (e.isPrimary) finish()
      }}
      onPointerCancel={(e) => e.isPrimary && finish()}
    />
  )
}

export function EditPanel({
  img,
  change,
  where,
  maskOnly,
  brush,
  onBrush,
  onClose,
}: {
  img: StudioImage
  change: Change
  where: Where
  /** The model can only change a marked area. */
  maskOnly: boolean
  brush: number
  onBrush: (n: number) => void
  onClose: () => void
}) {
  const t = useT()
  const { editImage, status } = useStudio()
  const toast = useToast()
  const { text, setText, strokes, setWhere, undo } = change
  const masking = where === 'marked'
  const outpaint = where === 'outpaint'
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fieldId = useId()
  const brushId = useId()
  const area = useRef<HTMLTextAreaElement>(null)
  const maskNoteId = useId()
  useLayoutEffect(() => {
    area.current?.focus()
  }, [])
  const kind = where === 'whole' ? 'bearbeiten' : 'retusche'
  const est = approx(expectedChange(kind, img.width, img.height, status))
  const other = status?.features?.images?.changes?.[kind]
  const submit = async () => {
    if (!text.trim()) return
    if (masking && !strokes.length) {
      setError(t(maskOnly ? 'image.tools.edit.markFirst' : 'image.tools.edit.markOrWhole'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      const blob = outpaint ? 'outpaint' : masking ? await maskBlob(strokes, img.width, img.height) : null
      const job = await editImage(img, text.trim(), blob)
      change.done()
      toast(t(masking ? 'image.tools.edit.retouchQueued' : 'image.tools.edit.changeQueued', { sheet: job.sheet }))
      onClose()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <form
      className="edit-panel"
      aria-label={t('image.tools.edit.form')}
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          onClose()
        }
        if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
          e.preventDefault()
          void submit()
        }
      }}
    >
      <div className="edit-panel__head">
        <h3 className="edit-panel__title">
          <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden /> {t('image.tools.edit.title')}
        </h3>
        <IconButton label={t('image.tools.edit.close')} size="sm" onClick={onClose}>
          <X width={15} height={15} aria-hidden />
        </IconButton>
      </div>
      <label htmlFor={fieldId} className="field__label">
        {t('image.tools.edit.what')}
      </label>
      <textarea
        id={fieldId}
        ref={area}
        className="input edit-panel__input"
        rows={3}
        maxLength={4000}
        value={text}
        {...englishFieldProps(text)}
        aria-describedby={maskOnly ? maskNoteId : undefined}
        placeholder={masking ? t('image.tools.edit.placeholderMask') : t('image.tools.edit.placeholder')}
        onChange={(e) => setText(e.target.value)}
      />
      <label className="edit-panel__check">
        <input type="checkbox" checked={outpaint} onChange={(e) => setWhere(e.target.checked ? 'outpaint' : strokes.length ? 'marked' : 'whole')} />
        {t('image.tools.edit.outpaint')}
      </label>
      {outpaint ? null : maskOnly ? (
        <p className="edit-panel__note" id={maskNoteId}>
          {t('platform.tools.maskOnly')}
        </p>
      ) : (
        <label className="edit-panel__check">
          <input type="checkbox" checked={masking} onChange={(e) => setWhere(e.target.checked ? 'marked' : 'whole')} />
          {t('image.tools.edit.onlyArea')}
        </label>
      )}
      {masking && (
        <div className="edit-panel__brush">
          <Brush width={15} height={15} strokeWidth={1.75} aria-hidden />
          <label htmlFor={brushId} className="sr-only">
            {t('image.tools.edit.brushSize')}
          </label>
          <input
            id={brushId}
            type="range"
            className="range"
            min={8}
            max={96}
            step={4}
            value={brush}
            aria-valuetext={t('image.tools.edit.pixels', { n: brush })}
            onChange={(e) => onBrush(Number(e.target.value))}
          />
          <button
            type="button"
            className="btn btn--ghost btn--xs"
            disabled={!undo}
            onClick={undo}
            title={t('image.tools.edit.undoTitle', { keys: `${modKey()}Z` })}
          >
            <Undo2 width={13} height={13} aria-hidden />
            {t('image.tools.edit.undo')}
          </button>
          <button type="button" className="btn btn--ghost btn--xs" disabled={!strokes.length} onClick={change.clear}>
            <Eraser width={13} height={13} aria-hidden />
            {t('image.tools.edit.clear')}
          </button>
        </div>
      )}
      {masking && <p className="edit-panel__note">{t('image.tools.edit.markHint')}</p>}
      {other && <p className="edit-panel__note">{t('image.tools.edit.otherModel', { name: other.name })}</p>}
      {where === 'whole' && shrinksWhenChanged(img.width, img.height) && <p className="edit-panel__note">{t('image.tools.edit.shrinks')}</p>}
      {outpaint && shrinksWithMoreAround(img.width, img.height) && <p className="edit-panel__note">{t('image.tools.edit.shrinksAround')}</p>}
      <p className="edit-panel__note">
        {t('image.tools.edit.note')}
      </p>
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="edit-panel__actions">
        <button type="button" className="btn btn--ghost" onClick={onClose}>
          {t('image.tools.edit.cancel')}
        </button>
        <button type="submit" className="btn btn--primary" disabled={busy || !text.trim()}>
          {busy ? <Spinner size={14} /> : <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />}
          {masking ? t('image.tools.edit.changeArea') : t('image.tools.edit.change')}
          <span className="btn__hint">~{est}</span>
        </button>
      </div>
      {maskOnly && <EditModel>{t('image.tools.edit.wholeModel')}</EditModel>}
    </form>
  )
}

/** The download for changing a whole picture by instruction, where no installed model can. */
export function EditModel({ children }: { children?: ReactNode }) {
  const catalog = useModelList(true)
  // Stays the same one while it loads
  const [id, setId] = useState<string | null>(null)
  const next = editModel(catalog.list?.models ?? [])?.id ?? null
  if (!id && next) setId(next)
  return id ? <GetModel ids={[id]} catalog={catalog} purpose="image">{children}</GetModel> : null
}
