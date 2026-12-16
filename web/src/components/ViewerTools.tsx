import { forwardRef, useEffect, useId, useImperativeHandle, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { Brush, ChevronDown, ChevronsLeftRight, Download, Eraser, Maximize, Sparkles, Undo2, WandSparkles, X } from 'lucide-react'
import { downloadUrl } from '../api/client'
import type { StudioImage } from '../api/types'
import { FinalDeclined, errorText, useStudio } from '../state/studio'
import { REFINE, approx, strengthText, expectedKind, expectedSeconds } from '../lib/format'
import { MenuButton } from './ChatExtras'
import { ErrorNote, IconButton, Spinner, cx, useToast } from './ui'
import { englishFieldProps } from '../lib/promptTools'

/* ---------- Final from a draft: refine (default) or free ---------- */

/**
 * "Als Final verfeinern": the draft goes in as the starting picture (img2img, LABOR.md b). The
 * slider sets "nah am Entwurf ↔ frei" (0,35–0,75); "Frei neu rechnen" is the plain 40-step Final.
 */
/** Lets the viewer's E key start the same refine run as the button (same strength, same busy state). */
export interface FinalHandle {
  refine: () => void
}

export function FinalAction({
  img,
  disabledLabel,
  handle,
}: {
  img: StudioImage
  disabledLabel: string | null
  handle?: React.Ref<FinalHandle>
}) {
  const { finalFromImage, status } = useStudio()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [strength, setStrength] = useState<number>(REFINE.strength)
  const [busy, setBusy] = useState<'verfeinern' | 'text' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const sliderId = useId()
  const panelId = useId()
  const estRefine = expectedKind('final-verfeinern', img.width, img.height, status) * (0.4 + (0.6 * strength) / REFINE.strength)
  const estFree = expectedSeconds('final', img.width, img.height, status)

  useEffect(() => {
    setError(null)
    setOpen(false)
    setStrength(REFINE.strength)
  }, [img.id])

  const start = async (art: 'verfeinern' | 'text') => {
    setBusy(art)
    setError(null)
    try {
      const job = await finalFromImage(img, art === 'verfeinern' ? { art, strength } : { art })
      toast(job.spaeter ? `${job.sheet} · Final für später vorgemerkt` : `${job.sheet} · Final in der Warteschlange`)
      setOpen(false)
    } catch (err) {
      if (!(err instanceof FinalDeclined)) setError(`Final konnte nicht starten: ${errorText(err)}`)
    } finally {
      setBusy(null)
    }
  }

  useImperativeHandle(
    handle,
    () => ({
      refine: () => {
        if (!busy && !disabledLabel) void start('verfeinern')
      },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [busy, disabledLabel, strength, img],
  )

  if (disabledLabel)
    return (
      <button type="button" className="btn btn--primary btn--block" disabled>
        <span className="menu__reason">{disabledLabel}</span>
      </button>
    )

  return (
    <div className="final-act">
      <div className="final-act__row">
        <button type="button" className="btn btn--primary final-act__go" disabled={!!busy} onClick={() => start('verfeinern')}>
          {busy === 'verfeinern' ? <Spinner size={15} /> : <Sparkles width={16} height={16} strokeWidth={1.75} aria-hidden />}
          Als Final verfeinern
          <span className="btn__hint">~{approx(estRefine)}</span>
        </button>
        <IconButton
          label="Final-Einstellungen"
          className={cx('final-act__more', open && 'is-on')}
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((o) => !o)}
        >
          <ChevronDown width={16} height={16} strokeWidth={1.75} aria-hidden className="final-act__chev" />
        </IconButton>
      </div>
      {open && (
        <div className="final-act__panel" id={panelId}>
          <label htmlFor={sliderId} className="final-act__label">
            Wie frei? <span className="final-act__value">{strengthText(strength)}</span>
          </label>
          <div className="final-act__range">
            <span className="range-ends" aria-hidden>
              Nah am Entwurf
            </span>
            <input
              id={sliderId}
              type="range"
              className="range"
              min={REFINE.min}
              max={REFINE.max}
              step={0.05}
              value={strength}
              aria-valuetext={`${strengthText(strength)}, ${strength <= 0.45 ? 'nah am Entwurf' : strength >= 0.65 ? 'freier, etwas körniger' : 'empfohlen'}`}
              onChange={(e) => setStrength(Number(e.target.value))}
            />
            <span className="range-ends" aria-hidden>
              Frei
            </span>
          </div>
          <p className="final-act__note">
            Gleiche Komposition und Schrift, feineres Detail. 0,55 ist der gemessene Mittelweg; ab 0,7 wird es leicht körnig.
          </p>
          <button type="button" className="link-btn final-act__free" disabled={!!busy} onClick={() => start('text')}>
            {busy === 'text' && <Spinner size={13} />}
            Lieber frei neu rechnen (40 Schritte, ~{approx(estFree)}, anderes Bild)
          </button>
        </div>
      )}
      {error && <ErrorNote>{error}</ErrorNote>}
    </div>
  )
}

/* ---------- download (with or without metadata) and upscale ---------- */

export function DownloadMenu({ img }: { img: StudioImage }) {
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
      label="Herunterladen"
      title="Herunterladen: mit oder ohne Prompt und Seed in der Datei"
      className="btn btn--secondary"
      placement="up"
      items={[
        {
          key: 'mit',
          label: 'PNG mit Metadaten',
          hint: 'Prompt, Seed, Modell',
          icon: <Download width={15} height={15} strokeWidth={1.75} aria-hidden />,
          onSelect: () => go(true),
        },
        {
          key: 'ohne',
          label: 'PNG ohne Metadaten',
          hint: 'zum Teilen',
          icon: <Download width={15} height={15} strokeWidth={1.75} aria-hidden />,
          onSelect: () => go(false),
        },
      ]}
    >
      <Download width={15} height={15} strokeWidth={1.75} aria-hidden />
      Herunterladen
      <ChevronDown width={14} height={14} aria-hidden className="btn__chev" />
    </MenuButton>
  )
}

export function UpscaleMenu({ img }: { img: StudioImage }) {
  const { upscaleImage, status } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const run = async (f: 2 | 4) => {
    setBusy(true)
    try {
      const job = await upscaleImage(img, f)
      toast(`${job.sheet} · ${f}× in der Warteschlange`)
    } catch (err) {
      toast(`Hochskalieren geht nicht: ${errorText(err)}`, 'error')
    } finally {
      setBusy(false)
    }
  }
  const est = (f: 2 | 4) => approx(expectedKind(f === 2 ? 'hochskalieren-x2' : 'hochskalieren-x4', img.width, img.height, status))
  const tooBig = (f: number) => Math.max(img.width, img.height) * f > 6144
  return (
    <MenuButton
      label="Hochskalieren"
      title="Größer rechnen für Druck und 5K-Hintergründe (ESRGAN, ohne neues Bild)"
      className="btn btn--secondary"
      placement="up"
      disabled={busy}
      items={[
        {
          key: '2',
          label: `2× · ${img.width * 2} × ${img.height * 2}`,
          hint: tooBig(2) ? 'zu groß' : `~${est(2)}`,
          icon: <Maximize width={15} height={15} strokeWidth={1.75} aria-hidden />,
          disabled: tooBig(2),
          onSelect: () => run(2),
        },
        {
          key: '4',
          label: `4× · ${img.width * 4} × ${img.height * 4}`,
          hint: tooBig(4) ? 'zu groß' : `~${est(4)}`,
          icon: <Maximize width={15} height={15} strokeWidth={1.75} aria-hidden />,
          disabled: tooBig(4),
          onSelect: () => run(4),
        },
      ]}
    >
      {busy ? <Spinner size={14} /> : <Maximize width={15} height={15} strokeWidth={1.75} aria-hidden />}
      Hochskalieren
      <ChevronDown width={14} height={14} aria-hidden className="btn__chev" />
    </MenuButton>
  )
}

/* ---------- "Ändern …": instruction, optionally only inside a painted mask ---------- */

export interface MaskHandle {
  toBlob: () => Promise<Blob | null>
  clear: () => void
  /** Take back the last stroke (also ⌘Z / Ctrl+Z while painting). */
  undo: () => void
}

/** Snapshots for "Letzten Strich zurück": one per stroke, at most this many (about 4 MB each). */
const UNDO_LIMIT = 15

/**
 * Painting layer over the picture. Internal resolution is the image's own size, so the mask
 * matches pixel for pixel; strokes show as soft Signalblau (--accent). Pointer events stay here (no swipe).
 */
export const MaskCanvas = forwardRef<MaskHandle, { width: number; height: number; brush: number; onChange: (painted: boolean) => void }>(
  function MaskCanvas({ width, height, brush, onChange }, ref) {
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
      // the stroke colour only shows on screen (Signalblau from the CSS); the server reads the alpha channel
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
        aria-label="Stelle markieren: mit gedrückter Maustaste übermalen"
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
  const { editImage, status } = useStudio()
  const toast = useToast()
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fieldId = useId()
  const brushId = useId()
  const area = useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(() => {
    area.current?.focus()
  }, [])
  const est = approx(expectedKind('entwurf-bild', img.width, img.height, status))
  const submit = async () => {
    if (!text.trim()) return
    if (masking && !painted) {
      setError('Markier zuerst die Stelle, die sich ändern soll, oder schalte „Nur an einer Stelle“ aus.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const blob = masking ? await mask.current?.toBlob() : null
      const job = await editImage(img, text.trim(), blob ?? null)
      toast(`${job.sheet} · ${masking ? 'Retusche' : 'Änderung'} in der Warteschlange`)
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
      aria-label="Bild ändern"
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
          <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden /> Ändern
        </h3>
        <IconButton label="Ändern schließen" size="sm" onClick={onClose}>
          <X width={15} height={15} aria-hidden />
        </IconButton>
      </div>
      <label htmlFor={fieldId} className="field__label">
        Was soll sich ändern?
      </label>
      <textarea
        id={fieldId}
        ref={area}
        className="input edit-panel__input"
        rows={3}
        maxLength={4000}
        value={text}
        {...englishFieldProps(text)}
        placeholder={masking ? 'Was an die markierte Stelle soll, z. B. a hand-painted sign that reads "Café Luna"' : 'z. B. Change the sign so it reads "Café Luna"'}
        onChange={(e) => setText(e.target.value)}
      />
      <label className="edit-panel__check">
        <input type="checkbox" checked={masking} onChange={(e) => onMasking(e.target.checked)} />
        Nur an einer Stelle (im Bild übermalen)
      </label>
      {masking && (
        <div className="edit-panel__brush">
          <Brush width={15} height={15} strokeWidth={1.75} aria-hidden />
          <label htmlFor={brushId} className="sr-only">
            Pinselgröße
          </label>
          <input
            id={brushId}
            type="range"
            className="range"
            min={8}
            max={96}
            step={4}
            value={brush}
            aria-valuetext={`${brush} Pixel`}
            onChange={(e) => onBrush(Number(e.target.value))}
          />
          <button
            type="button"
            className="btn btn--ghost btn--xs"
            disabled={!painted}
            onClick={() => mask.current?.undo()}
            title="Letzten Strich zurücknehmen (⌘Z)"
          >
            <Undo2 width={13} height={13} aria-hidden />
            Zurück
          </button>
          <button type="button" className="btn btn--ghost btn--xs" disabled={!painted} onClick={() => mask.current?.clear()}>
            <Eraser width={13} height={13} aria-hidden />
            Leeren
          </button>
        </div>
      )}
      {masking && <p className="edit-panel__note">Markieren geht mit Maus oder Trackpad: Stelle im Bild übermalen.</p>}
      <p className="edit-panel__note">
        Gut für einzelne Dinge wie Schrift oder Gegenstände, schwach für Licht und Tageszeit. Englisch klappt am
        zuverlässigsten. Ändere immer vom Original aus, jede Runde macht das Bild etwas körniger.
      </p>
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="edit-panel__actions">
        <button type="button" className="btn btn--ghost" onClick={onClose}>
          Abbrechen
        </button>
        <button type="submit" className="btn btn--primary" disabled={busy || !text.trim()}>
          {busy ? <Spinner size={14} /> : <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />}
          {masking ? 'Stelle ändern' : 'Ändern'}
          <span className="btn__hint">~{est}</span>
        </button>
      </div>
    </form>
  )
}

/* ---------- compare draft and Final (key V) ---------- */

/** The draft over the Final, cut at a draggable line: left the draft, right the Final. */
export function CompareOverlay({ src, label = 'Entwurf' }: { src: string; label?: string }) {
  const [split, setSplit] = useState(50)
  const box = useRef<HTMLDivElement>(null)
  const dragging = useRef(false)
  const move = (clientX: number) => {
    const r = box.current?.getBoundingClientRect()
    if (!r || r.width === 0) return
    setSplit(Math.min(100, Math.max(0, ((clientX - r.left) / r.width) * 100)))
  }
  return (
    <div
      ref={box}
      className="compare"
      style={{ '--split': `${split}%` } as CSSProperties}
      onPointerDown={(e) => {
        if (e.button !== 0) return
        e.stopPropagation()
        dragging.current = true
        e.currentTarget.setPointerCapture(e.pointerId)
        move(e.clientX)
      }}
      onPointerMove={(e) => {
        e.stopPropagation()
        if (dragging.current) move(e.clientX)
      }}
      onPointerUp={(e) => {
        e.stopPropagation()
        dragging.current = false
      }}
    >
      <img className="compare__img" src={src} alt="" draggable={false} />
      <span className="compare__tag compare__tag--left" aria-hidden>
        {label}
      </span>
      <span className="compare__tag compare__tag--right" aria-hidden>
        Final
      </span>
      <div
        className="compare__handle"
        role="slider"
        tabIndex={0}
        aria-label="Vergleich: links der Entwurf, rechts das Final"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(split)}
        aria-valuetext={`${Math.round(split)} % Entwurf`}
        onKeyDown={(e) => {
          const step = e.shiftKey ? 10 : 2
          const d = e.key === 'ArrowRight' ? step : e.key === 'ArrowLeft' ? -step : 0
          if (e.key === 'Home') setSplit(0)
          else if (e.key === 'End') setSplit(100)
          else if (!d) return
          e.preventDefault()
          e.stopPropagation()
          if (d) setSplit((v) => Math.min(100, Math.max(0, v + d)))
        }}
      >
        <span className="compare__knob" aria-hidden>
          <ChevronsLeftRight width={16} height={16} strokeWidth={2} />
        </span>
      </div>
    </div>
  )
}
