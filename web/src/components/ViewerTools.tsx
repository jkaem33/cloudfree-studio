import { forwardRef, useEffect, useId, useImperativeHandle, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { Brush, ChevronDown, Download, Eraser, Maximize, Undo2, WandSparkles, X } from 'lucide-react'
import { downloadUrl } from '../api/client'
import type { StudioImage } from '../api/types'
import { errorText, useStudio } from '../state/studio'
import { approx, expectedKind } from '../lib/format'
import { MenuButton } from './ChatExtras'
import { ErrorNote, IconButton, Spinner, modKey, useToast } from './ui'
import { useT } from '../i18n'
import { englishFieldProps } from '../lib/promptTools'
import { useUnsaved } from '../lib/unsaved'
import { editMode, upscaleProblem } from '../lib/platform'

/* ---------- download (with or without metadata) and upscale ---------- */

export function DownloadMenu({ img }: { img: StudioImage }) {
  const t = useT()
  const go = (meta: boolean) => {
    const a = document.createElement('a')
    a.href = downloadUrl(img, meta)
    a.download = ''
    document.body.append(a)
    a.click()
    a.remove()
  }
  return (
    <MenuButton
      label={t('image.tools.download.label')}
      title={t('image.tools.download.title')}
      className="btn btn--secondary"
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

export interface MaskHandle {
  toBlob: () => Promise<Blob | null>
  clear: () => void
  /** Take back the last stroke (also ⌘Z / Ctrl+Z while painting). */
  undo: () => void
}

/** Snapshots for "Take back the last stroke": one per stroke, at most this many (about 4 MB each). */
const UNDO_LIMIT = 15

/**
 * Painting layer over the picture. Internal resolution is the image's own size, so the mask
 * matches pixel for pixel; strokes show as soft orange (--accent-2). Pointer events stay here (no swipe).
 */
export const MaskCanvas = forwardRef<MaskHandle, { width: number; height: number; brush: number; onChange: (painted: boolean) => void }>(
  function MaskCanvas({ width, height, brush, onChange }, ref) {
    const t = useT()
    const canvas = useRef<HTMLCanvasElement>(null)
    const last = useRef<{ x: number; y: number } | null>(null)
    const painted = useRef(false)
    const history = useRef<ImageData[]>([])
    const undo = () => {
      const c = canvas.current
      const ctx = c?.getContext('2d')
      const prev = history.current.pop()
      if (!c || !ctx || !prev) return
      ctx.putImageData(prev, 0, 0)
      if (history.current.length === 0) {
        painted.current = false
        onChange(false)
      }
    }
    const undoRef = useRef(undo)
    undoRef.current = undo
    useImperativeHandle(ref, () => ({
      toBlob: () =>
        new Promise((resolve) => {
          const c = canvas.current
          if (!c || !painted.current) return resolve(null)
          c.toBlob((b) => resolve(b), 'image/png')
        }),
      clear: () => {
        const c = canvas.current
        c?.getContext('2d')?.clearRect(0, 0, c.width, c.height)
        history.current = []
        painted.current = false
        onChange(false)
      },
      undo: () => undoRef.current(),
    }))
    // ⌘Z / Ctrl+Z takes back a stroke while painting (text fields keep their own undo)
    useEffect(() => {
      const onKey = (e: KeyboardEvent) => {
        if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== 'z') return
        if ((e.target as HTMLElement | null)?.closest?.('textarea, input')) return
        if (history.current.length === 0) return
        e.preventDefault()
        undoRef.current()
      }
      document.addEventListener('keydown', onKey)
      return () => document.removeEventListener('keydown', onKey)
    }, [])
    const point = (e: React.PointerEvent) => {
      const c = canvas.current!
      const r = c.getBoundingClientRect()
      return { x: ((e.clientX - r.left) / r.width) * c.width, y: ((e.clientY - r.top) / r.height) * c.height, scale: c.width / r.width }
    }
    const stroke = (from: { x: number; y: number }, to: { x: number; y: number }, scale: number) => {
      const c = canvas.current
      const ctx = c?.getContext('2d')
      if (!c || !ctx) return
      // the stroke colour only shows on screen (orange from the CSS); the server reads the alpha channel
      const ink = getComputedStyle(c).color
      ctx.strokeStyle = ink
      ctx.fillStyle = ink
      ctx.lineCap = 'round'
      ctx.lineJoin = 'round'
      ctx.lineWidth = brush * scale
      ctx.beginPath()
      ctx.moveTo(from.x, from.y)
      ctx.lineTo(to.x, to.y)
      ctx.stroke()
      if (!painted.current) {
        painted.current = true
        onChange(true)
      }
    }
    return (
      <canvas
        ref={canvas}
        width={width}
        height={height}
        className="mask-canvas"
        style={{ '--brush': `${brush}px` } as CSSProperties}
        aria-label={t('image.tools.mask.label')}
        role="img"
        onPointerDown={(e) => {
          if (e.button !== 0) return
          e.stopPropagation()
          e.currentTarget.setPointerCapture(e.pointerId)
          const c = canvas.current
          const ctx = c?.getContext('2d')
          if (c && ctx) {
            history.current.push(ctx.getImageData(0, 0, c.width, c.height))
            if (history.current.length > UNDO_LIMIT) history.current.shift()
          }
          const p = point(e)
          last.current = p
          stroke(p, { x: p.x + 0.01, y: p.y }, p.scale)
        }}
        onPointerMove={(e) => {
          e.stopPropagation()
          if (!last.current) return
          const p = point(e)
          stroke(last.current, p, p.scale)
          last.current = p
        }}
        onPointerUp={(e) => {
          e.stopPropagation()
          last.current = null
        }}
        onPointerCancel={() => {
          last.current = null
        }}
      />
    )
  },
)

export function EditPanel({
  img,
  masking,
  onMasking,
  painted,
  brush,
  onBrush,
  mask,
  onClose,
}: {
  img: StudioImage
  masking: boolean
  onMasking: (on: boolean) => void
  painted: boolean
  brush: number
  onBrush: (n: number) => void
  mask: React.RefObject<MaskHandle | null>
  onClose: () => void
}) {
  const t = useT()
  const { editImage, status } = useStudio()
  const toast = useToast()
  const [text, setText] = useState('')
  useUnsaved(!!text.trim())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fieldId = useId()
  const brushId = useId()
  const area = useRef<HTMLTextAreaElement>(null)
  const maskNoteId = useId()
  const [outpaint, setOutpaint] = useState(false)
  // a model that can only change a marked area (Z-Image Turbo on Windows/Linux): painting is on
  const maskOnly = editMode(status?.features) === 'mask'
  useLayoutEffect(() => {
    area.current?.focus()
  }, [])
  useEffect(() => {
    if (maskOnly && !masking && !outpaint) onMasking(true)
  }, [maskOnly, masking, onMasking, outpaint])
  const est = approx(expectedKind('entwurf-bild', img.width, img.height, status))
  const submit = async () => {
    if (!text.trim()) return
    if (!outpaint && masking && !painted) {
      setError(t('image.tools.edit.markFirst'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      const blob = outpaint ? 'outpaint' : masking ? await mask.current?.toBlob() : null
      const job = await editImage(img, text.trim(), blob ?? null)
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
        <input type="checkbox" checked={outpaint} onChange={event => {
          setOutpaint(event.target.checked)
          if (event.target.checked) onMasking(false)
        }} />
        {t('image.tools.edit.outpaint')}
      </label>
      {outpaint ? null : maskOnly ? (
        <p className="edit-panel__note" id={maskNoteId}>
          {t('platform.tools.maskOnly')}
        </p>
      ) : (
        <label className="edit-panel__check">
          <input type="checkbox" checked={masking} onChange={(e) => onMasking(e.target.checked)} />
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
            disabled={!painted}
            onClick={() => mask.current?.undo()}
            title={t('image.tools.edit.undoTitle', { keys: `${modKey()}Z` })}
          >
            <Undo2 width={13} height={13} aria-hidden />
            {t('image.tools.edit.undo')}
          </button>
          <button type="button" className="btn btn--ghost btn--xs" disabled={!painted} onClick={() => mask.current?.clear()}>
            <Eraser width={13} height={13} aria-hidden />
            {t('image.tools.edit.clear')}
          </button>
        </div>
      )}
      {masking && <p className="edit-panel__note">{t('image.tools.edit.markHint')}</p>}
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
    </form>
  )
}
