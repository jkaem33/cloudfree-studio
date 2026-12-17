import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { Check, ChevronLeft, ChevronRight, Columns2, Copy, Grid2x2, ImageOff, Info, Maximize2, MessageSquare, PencilLine, ScanSearch, Star, Trash2, WandSparkles, X, ZoomIn, ZoomOut } from 'lucide-react'
import type { StudioImage } from '../api/types'
import { imageSeconds, imageThumbUrl, imageUrl } from '../api/client'
import { FinalDeclined, errorText, useStudio } from '../state/studio'
import { MODEL_LABEL, PRESET_LABEL, REFINE, SIZES, artLabel, strengthText, duration, engineLabel, fullDate, integer, shortPrompt } from '../lib/format'
import { promptLang } from '../lib/promptTools'
import { StarRating, variantLabel } from './ImageExtras'
import { ImageDescription } from './Knowledge'
import { CompareOverlay, DownloadMenu, EditPanel, FinalAction, MaskCanvas, UpscaleMenu, type FinalHandle, type MaskHandle } from './ViewerTools'
import { IconButton, PHONE_QUERY, Spinner, copyText, cx, undoHint, useAnnounce, useMediaQuery, useToast, useToastHost } from './ui'
import { useT } from '../i18n'
import { editMode } from '../lib/platform'

interface Props {
  list: StudioImage[]
  index: number
  onIndex: (i: number) => void
  onClose: () => void
  onUsePrompt: (img: StudioImage) => void
  /** Open another image (e.g. the Final made from this draft). */
  onOpenImage: (img: StudioImage) => void
  /** Open an image that may not be loaded yet (the draft under a Final, the source of an edit). */
  onOpenId: (id: string) => void
  /** Where the picture was in the feed when it was opened: the viewer grows out of it. */
  from?: DOMRect | null
  /** "Discuss in chat" (kritik false) or "Get a review" (the critique loop); only when Qwen can see. */
  onDiscuss?: (img: StudioImage, kritik: boolean) => Promise<void> | void
}

const EASE = 'cubic-bezier(0.16, 1, 0.3, 1)'
const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

/** Transform that maps the box `to` onto the box `from` (both in viewport coordinates). */
function invert(from: DOMRect, to: DOMRect) {
  const s = from.width / to.width
  return `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${s})`
}

/** Zoom of the picture inside its frame: scale over the fitted size, offset in px (origin top left). */
interface Zoom {
  s: number
  x: number
  y: number
}

/** Keep the zoomed picture covering its frame: no empty strip at any edge. */
function clampZoom(z: Zoom, w: number, h: number): Zoom {
  return { s: z.s, x: Math.min(0, Math.max(w - w * z.s, z.x)), y: Math.min(0, Math.max(h - h * z.s, z.y)) }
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

export function Viewer({ list, index, onIndex, onClose, onUsePrompt, onOpenId, from, onDiscuss }: Props) {
  const t = useT()
  const { deleteImage, restoreImage, toggleFavorite, variantsFromImage, finalFromImage, jobs, gallery, status } = useStudio()
  const toast = useToast()
  const dialog = useRef<HTMLDialogElement>(null)
  const frame = useRef<HTMLDivElement>(null)
  const pic = useRef<HTMLDivElement>(null)
  const full = useRef<HTMLImageElement>(null)
  const sheet = useRef<HTMLElement>(null)
  const mobile = useMediaQuery(PHONE_QUERY)
  const [infoOpen, setInfoOpen] = useState(!mobile)
  const [deleting, setDeleting] = useState(false)
  const [discussing, setDiscussing] = useState<'chat' | 'kritik' | null>(null)
  const discuss = async (kritik: boolean) => {
    if (!onDiscuss || discussing) return
    setDiscussing(kritik ? 'kritik' : 'chat')
    try {
      await onDiscuss(list[index], kritik)
    } finally {
      setDiscussing(null)
    }
  }
  const [variantsBusy, setVariantsBusy] = useState(false)
  const [copied, setCopied] = useState<'prompt' | 'negative' | 'seed' | null>(null)
  const announce = useAnnounce()
  /** "Change …" panel, painting a mask, comparing draft and Final (V). */
  const [editOpen, setEditOpen] = useState(false)
  const [masking, setMasking] = useState(false)
  const [painted, setPainted] = useState(false)
  const [brush, setBrush] = useState(40)
  const [compare, setCompare] = useState(false)
  const maskRef = useRef<MaskHandle>(null)
  const finalRef = useRef<FinalHandle>(null)
  const stage = useRef<HTMLDivElement>(null)
  /** Zoom (Z, double click, pinch, ⌘ scroll): null = fitted. Swiping pauses while zoomed. */
  const [zoom, setZoomState] = useState<Zoom | null>(null)
  const [zoomAnim, setZoomAnim] = useState(false)
  const [panning, setPanning] = useState(false)
  const [zoomNote, setZoomNote] = useState('')
  const zoomRef = useRef<Zoom | null>(null)
  const setZoom = (z: Zoom | null, animate = false) => {
    zoomRef.current = z
    setZoomAnim(animate && !reduceMotion())
    setZoomState(z)
  }
  const pan = useRef<{ id: number; x: number; y: number; ox: number; oy: number } | null>(null)
  const editButton = useRef<HTMLButtonElement>(null)
  /** Close "Change …" and give focus back to its button (the form unmounts while it holds focus). */
  const closeEdit = useCallback(() => {
    setEditOpen(false)
    setMasking(false)
    setPainted(false)
    requestAnimationFrame(() => editButton.current?.focus())
  }, [])
  const [loaded, setLoaded] = useState(false)
  /** The image file is gone (moved away, never written): say so instead of spinning forever. */
  const [failed, setFailed] = useState(false)
  const [promptOpen, setPromptOpen] = useState(false)
  const [closing, setClosing] = useState<'fly' | 'fade' | null>(null)
  /** The last step came from a swipe: the new picture slides in from this side. */
  const enterFrom = useRef<number>(0)
  const outAnim = useRef<Animation | null>(null)
  const img = list[index]
  /** The image on screen: closing returns focus to its tile in the feed. */
  const shownIdRef = useRef(img?.id)
  useEffect(() => {
    shownIdRef.current = img?.id
  }, [img?.id])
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
    // close the modal first: while it is open the rest of the page is inert and focus() is lost.
    // Focus goes to the tile of the image shown last (after ← → that is not the opener), else back.
    return () => {
      if (d?.open) d.close()
      const id = shownIdRef.current
      const found = id ? document.querySelector<HTMLElement>(`.feed [data-image-id="${CSS.escape(id)}"]`) : null
      // only a visible feed (opened from a storyboard or the chat, the gallery pane is hidden)
      const tile = found && found.getClientRects().length > 0 ? found : null
      const target = tile ?? (prev?.isConnected ? prev : null)
      tile?.scrollIntoView({ block: 'nearest' })
      requestAnimationFrame(() => {
        // something else took focus meanwhile ("Use prompt" focuses the prompt): leave it.
        // The opener itself does not count: closing a modal <dialog> hands focus back to it.
        const now = document.activeElement
        if (now && now !== document.body && now !== prev) return
        target?.focus({ preventScroll: true })
      })
    }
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
    setFailed(false)
    setPromptOpen(false)
    setEditOpen(false)
    setMasking(false)
    setPainted(false)
    setCompare(false)
    zoomRef.current = null
    setZoomState(null)
    setZoomNote('')
  }, [img?.id])

  // a new window size changes the fitted size: start fitted again
  useEffect(() => {
    const on = () => {
      if (zoomRef.current) setZoom(null)
    }
    window.addEventListener('resize', on)
    return () => window.removeEventListener('resize', on)
  }, [])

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
  // disabled (e.g. "Refine as final"), focus falls back to <body> and a dialog-level
  // handler would never see the key again. Keyboard steps are instant (frequent action).
  // F = favorite, V = compare with the draft, ⌫ = Trash (with undo).
  // E = refine as final, P = use prompt, Z / + / − / 0 = zoom (arrows pan while zoomed).
  type KeyActions = Record<'fav' | 'compare' | 'trash' | 'final' | 'prompt' | 'zoom' | 'zoomIn' | 'zoomOut' | 'fit', () => void> & {
    pan: (dx: number, dy: number) => void
  }
  const noop = () => {}
  const keyActions = useRef<KeyActions>({
    fav: noop,
    compare: noop,
    trash: noop,
    final: noop,
    prompt: noop,
    zoom: noop,
    zoomIn: noop,
    zoomOut: noop,
    fit: noop,
    pan: noop,
  })
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return
      if ((e.target as HTMLElement | null)?.closest?.('textarea, input, select, [role="slider"], [role="menu"]')) return
      if (document.querySelector('dialog[open].confirm')) return
      // "Change …" open (typing, painting a mask): no viewer shortcuts. ⌫ there means
      // "undo my stroke", never "trash the picture" (and never the browser's "back");
      // arrows must not leave the edit.
      if (editOpen || masking) {
        if (e.key === 'Backspace' || e.key === 'Delete') {
          e.preventDefault()
          if (masking) maskRef.current?.undo()
        }
        return
      }
      const key = e.key.toLowerCase()
      const simple: Partial<Record<string, keyof KeyActions>> = {
        f: 'fav',
        e: 'final',
        p: 'prompt',
        z: 'zoom',
        '+': 'zoomIn',
        '=': 'zoomIn',
        '-': 'zoomOut',
        '0': 'fit',
      }
      const act = simple[key]
      if (act && act !== 'pan') {
        e.preventDefault()
        keyActions.current[act]()
        return
      }
      if (key === 'v') {
        e.preventDefault()
        keyActions.current.compare()
        return
      }
      if (e.key === 'Backspace' || e.key === 'Delete') {
        e.preventDefault()
        keyActions.current.trash()
        return
      }
      // zoomed in: the arrows move the picture instead of stepping to the next one
      if (zoomRef.current && e.key.startsWith('Arrow')) {
        e.preventDefault()
        const d = e.shiftKey ? 240 : 80
        keyActions.current.pan(
          e.key === 'ArrowLeft' ? d : e.key === 'ArrowRight' ? -d : 0,
          e.key === 'ArrowUp' ? d : e.key === 'ArrowDown' ? -d : 0,
        )
        return
      }
      const delta = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0
      if (!delta) return
      const next = index + delta
      e.preventDefault()
      if (next >= 0 && next < list.length) onIndex(next)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [editOpen, masking, index, list.length, onIndex])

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
    // painting a mask or dragging the comparison line is not a swipe
    if ((e.target as HTMLElement).closest('.mask-canvas, .compare')) return
    // zoomed in: dragging the picture moves it; no swipe to the next image
    if (zoomRef.current) {
      if (e.button !== 0 || !(e.target as HTMLElement).closest('.viewer__pic')) return
      const z = zoomRef.current
      pan.current = { id: e.pointerId, x: e.clientX, y: e.clientY, ox: z.x, oy: z.y }
      ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
      setPanning(true)
      return
    }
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
    const p = pan.current
    if (p && p.id === e.pointerId) {
      const z = zoomRef.current
      const r = pic.current?.getBoundingClientRect()
      if (z && r) setZoom(clampZoom({ s: z.s, x: p.ox + e.clientX - p.x, y: p.oy + e.clientY - p.y }, r.width, r.height))
      return
    }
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
    if (pan.current && pan.current.id === e.pointerId) {
      pan.current = null
      setPanning(false)
      return
    }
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

  /* ---------- zoom: Z and double click toggle 100 %, trackpad pinch and ⌘ scroll zoom, scroll pans ---------- */

  const canZoomRef = useRef(false)
  /** Scale that shows one image pixel per CSS pixel ("100 %"). */
  const naturalScale = () => {
    const r = pic.current?.getBoundingClientRect()
    return r && r.width > 0 && img ? img.width / r.width : 1
  }
  const zoomTo = (target: number, ax?: number, ay?: number, animate = false) => {
    const r = pic.current?.getBoundingClientRect()
    if (!r || r.width === 0) return
    const cur = zoomRef.current ?? { s: 1, x: 0, y: 0 }
    const max = Math.max(2, naturalScale() * 4)
    const s = Math.min(max, Math.max(1, target))
    if (s <= 1.001) {
      setZoom(null, animate)
      return
    }
    // keep the point under the cursor (or the middle) where it is
    const px = ax ?? r.width / 2
    const py = ay ?? r.height / 2
    const cx = (px - cur.x) / cur.s
    const cy = (py - cur.y) / cur.s
    setZoom(clampZoom({ s, x: px - cx * s, y: py - cy * s }, r.width, r.height), animate)
  }
  const percent = (s: number) => Math.round((s / naturalScale()) * 100)
  const toggleZoom = (ax?: number, ay?: number) => {
    if (!canZoomRef.current) return
    if (zoomRef.current) {
      zoomTo(1, undefined, undefined, true)
      setZoomNote(t('image.viewer.fitted'))
      return
    }
    setCompare(false)
    const one = naturalScale()
    // a picture already shown at (nearly) full size gets 200 % instead
    const target = one > 1.1 ? one : 2 * one > 1.1 ? 2 * one : 2
    zoomTo(target, ax, ay, true)
    setZoomNote(t('image.viewer.zoom', { percent: percent(Math.min(target, Math.max(2, one * 4))) }))
  }

  useEffect(() => {
    const el = stage.current
    if (!el) return
    const at = (e: { clientX: number; clientY: number }) => {
      const r = pic.current?.getBoundingClientRect()
      return r ? { x: e.clientX - r.left, y: e.clientY - r.top } : { x: undefined, y: undefined }
    }
    let gestureBase: number | null = null
    const onWheel = (e: WheelEvent) => {
      if (!canZoomRef.current) return
      // trackpad pinch arrives as a wheel with ctrlKey (Chrome, Firefox); ⌘ scroll zooms too
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault()
        if (gestureBase != null) return
        const p = at(e)
        zoomTo((zoomRef.current?.s ?? 1) * Math.exp(-e.deltaY * 0.01), p.x, p.y)
        return
      }
      const z = zoomRef.current
      const r = pic.current?.getBoundingClientRect()
      if (!z || !r) return
      e.preventDefault()
      setZoom(clampZoom({ s: z.s, x: z.x - e.deltaX, y: z.y - e.deltaY }, r.width, r.height))
    }
    // Safari: pinch comes as gesture events with a scale since the gesture began
    type Gesture = Event & { scale: number; clientX: number; clientY: number }
    const onGestureStart = (e: Event) => {
      if (!canZoomRef.current) return
      e.preventDefault()
      gestureBase = zoomRef.current?.s ?? 1
    }
    const onGestureChange = (e: Event) => {
      if (gestureBase == null) return
      e.preventDefault()
      const g = e as Gesture
      const p = at(g)
      zoomTo(gestureBase * g.scale, p.x, p.y)
    }
    const onGestureEnd = (e: Event) => {
      if (gestureBase == null) return
      e.preventDefault()
      gestureBase = null
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    el.addEventListener('gesturestart', onGestureStart)
    el.addEventListener('gesturechange', onGestureChange)
    el.addEventListener('gestureend', onGestureEnd)
    return () => {
      el.removeEventListener('wheel', onWheel)
      el.removeEventListener('gesturestart', onGestureStart)
      el.removeEventListener('gesturechange', onGestureChange)
      el.removeEventListener('gestureend', onGestureEnd)
    }
    // the handlers read refs; zoomTo only needs the current picture
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [img?.id])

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
          t.job.parent_id === img.job_id &&
          t.job.preset === 'final' &&
          t.job.state !== 'abgebrochen' &&
          t.job.state !== 'fehler' &&
          t.job.state !== 'fertig',
      )?.job.sheet
    : undefined
  // older drafts: the job list holds only the last 20 jobs, the server knows the Final
  const finalImage = img.job_id ? gallery.images.find((i) => i.parent_id === img.job_id && i.preset === 'final') : undefined
  const finalId = finalImage?.id ?? img.final_id ?? null
  const engine = engineLabel(img.engine, img.engine_label)
  const art = artLabel(img.art, img.upscale)
  const variant = variantLabel(img)
  // edits and upscales need a size Studio offers (an upscaled picture is already final size)
  const offeredSize = SIZES.some((x) => x.w === img.width && x.h === img.height)
  const canEdit = offeredSize && !failed
  // an edit's prompt is the wrapped instruction: no text-to-image variants from it
  const edited = img.art === 'bearbeiten' || img.art === 'retusche'

  // "3 von 123.456" while only the first pages are loaded: the whole gallery counts, not the loaded part
  const wholeGallery = list.length === gallery.images.length && list.length > 1
  const total = wholeGallery ? (gallery.total ?? status?.images_total ?? null) : null
  const ofText =
    total != null && total >= list.length ? integer(total) : gallery.nextCursor && list.length > 1 ? `${integer(list.length)}+` : integer(list.length)
  const longPrompt = img.prompt.length > 420 || img.prompt.split('\n').length > 8

  const doCopy = async (what: 'prompt' | 'negative' | 'seed', text: string) => {
    if (await copyText(text)) {
      announce(
        what === 'prompt' ? t('image.viewer.copiedPrompt') : what === 'negative' ? t('image.viewer.copiedNegative') : t('image.viewer.copiedSeed'),
      )
      setCopied(what)
      window.setTimeout(() => setCopied(null), 1500)
    }
  }

  const fav = async () => {
    try {
      const next = await toggleFavorite(img)
      const sheet = img.sheet ?? t('image.viewer.image')
      toast(next.favorit ? t('image.viewer.isFavorite', { sheet }) : t('image.viewer.notFavorite', { sheet }))
    } catch (err) {
      toast(t('image.viewer.favoriteFailed', { error: errorText(err) }), 'error')
    }
  }
  // no confirm dialog: the image goes to the trash at once and the toast offers "Undo"
  const trash = async () => {
    if (deleting) return
    setDeleting(true)
    try {
      await deleteImage(img.id)
      const id = img.id
      const sheet = img.sheet ?? t('image.viewer.image')
      toast(t('image.viewer.inTrash', { sheet, hint: undoHint() }), 'neutral', {
        label: t('common.action.undo'),
        undo: true,
        onClick: async () => {
          try {
            await restoreImage(id)
            toast(t('image.viewer.isBack', { sheet }))
          } catch (err) {
            toast(t('image.viewer.restoreFailed', { error: errorText(err) }), 'error')
          }
        },
      })
    } catch (err) {
      toast(t('image.viewer.trashFailed', { error: errorText(err) }), 'error')
    } finally {
      setDeleting(false)
    }
  }
  const variants = async () => {
    setVariantsBusy(true)
    try {
      const made = await variantsFromImage(img)
      toast(t('image.viewer.variantsQueued', { first: made[0]?.sheet ?? '', last: made[made.length - 1]?.sheet ?? '' }))
    } catch (err) {
      toast(t('image.viewer.variantsFailed', { error: errorText(err) }), 'error')
    } finally {
      setVariantsBusy(false)
    }
  }
  const canZoom = !failed && !editOpen && !masking
  canZoomRef.current = canZoom
  const finalByKey = async () => {
    if (img.preset !== 'entwurf') {
      toast(img.preset === 'final' ? t('image.viewer.alreadyFinal') : t('image.viewer.noFinal'))
      return
    }
    if (!canEdit) {
      toast(t('image.viewer.noFinalSize'))
      return
    }
    if (finalId) {
      onOpenId(finalId)
      return
    }
    if (existingFinal) {
      toast(t('image.viewer.finalOrdered', { sheet: existingFinal }))
      return
    }
    // the button's own run (its strength, its busy state); on the phone the panel may be hidden
    if (finalRef.current) {
      finalRef.current.refine()
      return
    }
    try {
      const job = await finalFromImage(img, { art: 'verfeinern', strength: REFINE.strength })
      toast(job.spaeter ? t('image.viewer.finalLater', { sheet: job.sheet }) : t('image.viewer.finalQueued', { sheet: job.sheet }))
    } catch (err) {
      if (!(err instanceof FinalDeclined)) toast(t('image.viewer.finalFailed', { error: errorText(err) }), 'error')
    }
  }
  keyActions.current = {
    fav: () => void fav(),
    compare: () => {
      if (!img.draft) return
      setCompare((c) => !c)
      setZoom(null)
    },
    trash: () => void trash(),
    final: () => void finalByKey(),
    prompt: () => onUsePrompt(img),
    zoom: () => toggleZoom(),
    zoomIn: () => {
      if (!canZoom) return
      setCompare(false)
      const s = (zoomRef.current?.s ?? 1) * 1.5
      zoomTo(s, undefined, undefined, true)
      setZoomNote(t('image.viewer.zoom', { percent: percent(Math.min(s, Math.max(2, naturalScale() * 4))) }))
    },
    zoomOut: () => {
      if (!zoomRef.current) return
      const s = zoomRef.current.s / 1.5
      zoomTo(s, undefined, undefined, true)
      setZoomNote(s <= 1.001 ? t('image.viewer.fitted') : t('image.viewer.zoom', { percent: percent(s) }))
    },
    fit: () => {
      if (!zoomRef.current) return
      zoomTo(1, undefined, undefined, true)
      setZoomNote(t('image.viewer.fitted'))
    },
    pan: (dx, dy) => {
      const z = zoomRef.current
      const r = pic.current?.getBoundingClientRect()
      if (z && r) setZoom(clampZoom({ s: z.s, x: z.x + dx, y: z.y + dy }, r.width, r.height), true)
    },
  }

  return (
    <dialog
      ref={dialog}
      className={cx('viewer', closing && 'is-closing', closing && `is-closing--${closing}`)}
      aria-label={t('image.viewer.dialog', { n: index + 1, total: ofText })}
      tabIndex={-1}
      onCancel={(e) => {
        e.preventDefault()
        // Esc with "Change …" open (focus on the canvas or the dialog itself): close only the panel
        if (editOpen) closeEdit()
        else if (zoomRef.current) {
          zoomTo(1, undefined, undefined, true)
          setZoomNote(t('image.viewer.fitted'))
        } else close()
      }}
    >
      <div className={cx('viewer__layout', infoOpen && 'has-info')}>
        <div
          className="viewer__stage"
          ref={stage}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
        >
          <div className="viewer__bar">
            <span className="viewer__count">
              {t('image.viewer.count', { n: index + 1, total: ofText })}
            </span>
            <div className="viewer__bar-actions">
              {canZoom && (
                <IconButton
                  label={zoom ? t('image.viewer.fit') : t('image.viewer.actualSize')}
                  onClick={() => toggleZoom()}
                  className="viewer__btn"
                >
                  {zoom ? (
                    <ZoomOut width={20} height={20} strokeWidth={1.75} aria-hidden />
                  ) : (
                    <ZoomIn width={20} height={20} strokeWidth={1.75} aria-hidden />
                  )}
                </IconButton>
              )}
              {mobile && (
                <IconButton
                  label={infoOpen ? t('image.viewer.hideDetails') : t('image.viewer.showDetails')}
                  aria-pressed={infoOpen}
                  onClick={() => setInfoOpen((v) => !v)}
                  className="viewer__btn"
                >
                  <Info width={20} height={20} strokeWidth={1.75} aria-hidden />
                </IconButton>
              )}
              <IconButton label={t('image.viewer.close')} onClick={close} className="viewer__btn">
                <X width={20} height={20} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </div>
          </div>

          <div className="viewer__frame" ref={frame}>
            <div
              className={cx('viewer__pic', canZoom && 'can-zoom', zoom && 'is-zoomed', panning && 'is-panning')}
              ref={pic}
              style={{ '--ar': img.width / img.height } as CSSProperties}
              onDoubleClick={(e) => {
                if (!canZoom || (e.target as HTMLElement).closest('.compare, .mask-canvas')) return
                const r = pic.current?.getBoundingClientRect()
                toggleZoom(r ? e.clientX - r.left : undefined, r ? e.clientY - r.top : undefined)
              }}
            >
              <div
                className={cx('viewer__zoom', zoomAnim && 'is-animating')}
                style={zoom ? { transform: `translate(${zoom.x}px, ${zoom.y}px) scale(${zoom.s})` } : undefined}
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
                  // the German description when Studio wrote one, else the prompt in its own language
                  alt={img.beschreibung || shortPrompt(img.prompt, 140)}
                  lang={img.beschreibung ? undefined : (promptLang(img.prompt) ?? undefined)}
                  className={cx('viewer__img', loaded && 'is-loaded')}
                  onLoad={() => setLoaded(true)}
                  onError={() => setFailed(true)}
                  draggable={false}
                />
              )}
              </div>
              {!failed && compare && img.draft?.url && <CompareOverlay src={img.draft.url} label={t('image.viewer.draftCompare', { sheet: img.draft.sheet ?? '' })} />}
              {!failed && editOpen && masking && (
                <MaskCanvas ref={maskRef} width={img.width} height={img.height} brush={brush} onChange={setPainted} />
              )}
              {failed ? (
                <div className="viewer__missing" role="status">
                  <ImageOff width={22} height={22} strokeWidth={1.75} aria-hidden />
                  <p className="viewer__missing-title">{t('image.viewer.fileMissing')}</p>
                  <p className="viewer__missing-file">{img.file ?? img.filename ?? img.id}</p>
                </div>
              ) : (
                !loaded && <Spinner size={18} label={t('image.viewer.loading')} />
              )}
            </div>
          </div>

          {!mobile && index > 0 && !masking && (
            <IconButton label={t('image.viewer.previous')} onClick={() => go(-1)} className="viewer__nav viewer__nav--prev">
              <ChevronLeft width={22} height={22} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
          {!mobile && index < list.length - 1 && !masking && (
            <IconButton label={t('image.viewer.next')} onClick={() => go(1)} className="viewer__nav viewer__nav--next">
              <ChevronRight width={22} height={22} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
          {zoom && (
            <div className="viewer__zoombar">
              <span className="viewer__zoompct" aria-hidden>
                {t('image.viewer.zoomPercent', { percent: percent(zoom.s) })}
              </span>
              <span className="viewer__zoomhint" aria-hidden>
                {t('image.viewer.dragToMove')}
              </span>
              <button type="button" className="viewer__zoomfit" onClick={() => toggleZoom()}>
                {t('image.viewer.fitButton')}
              </button>
            </div>
          )}
          <p className="sr-only" role="status">
            {zoomNote}
          </p>
        </div>

        {infoOpen && (
          <section className="viewer__info" aria-label={t('image.viewer.details')} ref={sheet}>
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
              <h2 className="viewer__title">{img.sheet ?? t('image.viewer.image')}</h2>
              <span className={cx('tag', img.preset === 'final' && 'tag--final')}>{PRESET_LABEL[img.preset] ?? img.preset}</span>
              {art && <span className="tag">{art}</span>}
              {variant && <span className="tag">{t('image.viewer.variant', { variant })}</span>}
              <IconButton
                label={img.favorit ? t('image.viewer.unfavorite') : t('image.viewer.favorite')}
                aria-pressed={!!img.favorit}
                className={cx('viewer__fav', img.favorit && 'is-on')}
                onClick={fav}
              >
                <Star width={18} height={18} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </div>
            {(img.draft || img.source) && (
              <div className="viewer__pair">
                {img.draft ? (
                  <>
                    <span className="viewer__pair-text">
                      {t('image.viewer.fromDraft')}{' '}
                      <button type="button" className="link-btn" onClick={() => onOpenId(img.draft!.id)}>
                        {img.draft.sheet ?? t('image.viewer.open')}
                      </button>
                      {img.art === 'verfeinern' && img.strength != null
                        ? t('image.viewer.refined', { strength: strengthText(img.strength) })
                        : ''}
                    </span>
                    <button
                      type="button"
                      className={cx('btn btn--secondary btn--xs', compare && 'is-pressed')}
                      aria-pressed={compare}
                      onClick={() => {
                        setCompare((c) => !c)
                        setZoom(null)
                      }}
                      title={t('image.viewer.compareTitle')}
                    >
                      <Columns2 width={13} height={13} aria-hidden />
                      {t('image.viewer.compare')}
                    </button>
                  </>
                ) : img.source ? (
                  <span className="viewer__pair-text">
                    {img.art === 'hochskalieren' ? t('image.viewer.upscaledFrom') : t('image.viewer.changedFrom')}
                    <button type="button" className="link-btn" onClick={() => onOpenId(img.source!.id)}>
                      {img.source.sheet ?? t('image.viewer.original')}
                    </button>
                  </span>
                ) : null}
              </div>
            )}

            <div className="viewer__block">
              <div className="viewer__label-row">
                <span className="viewer__label">{t('image.viewer.prompt')}</span>
                <button type="button" className="link-btn" onClick={() => doCopy('prompt', img.prompt)}>
                  {copied === 'prompt' ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
                  <span className="sr-only">{t('image.viewer.promptSr')}</span>
                  {copied === 'prompt' ? t('image.viewer.copied') : t('image.viewer.copy')}
                </button>
              </div>
              {img.anweisung && <p className="viewer__instruction">{t('image.viewer.instruction', { text: img.anweisung })}</p>}
              <p className={cx('viewer__prompt', longPrompt && !promptOpen && 'is-clamped')} lang={promptLang(img.prompt) ?? undefined}>
                {img.prompt}
              </p>
              {longPrompt && (
                <button
                  type="button"
                  className="link-btn link-btn--muted viewer__more"
                  aria-expanded={promptOpen}
                  onClick={() => setPromptOpen((o) => !o)}
                >
                  {promptOpen ? t('image.viewer.showLess') : t('image.viewer.showMore')}
                </button>
              )}
              {img.negative_prompt && (
                <>
                  <div className="viewer__label-row viewer__label-row--neg">
                    <span className="viewer__label">{t('image.viewer.negative')}</span>
                    <button type="button" className="link-btn" onClick={() => doCopy('negative', img.negative_prompt ?? '')}>
                      {copied === 'negative' ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
                      <span className="sr-only">{t('image.viewer.negativeSr')}</span>
                      {copied === 'negative' ? t('image.viewer.copied') : t('image.viewer.copy')}
                    </button>
                  </div>
                  <p className="viewer__prompt viewer__prompt--neg is-clamped" lang={promptLang(img.negative_prompt) ?? undefined}>
                    {img.negative_prompt}
                  </p>
                </>
              )}
            </div>

            <ImageDescription img={img} />

            <dl className="specs">
              <div>
                <dt>{t('image.viewer.seed')}</dt>
                <dd>
                  <button
                    type="button"
                    className="specs__copy"
                    onClick={() => doCopy('seed', String(img.seed))}
                    title={t('image.viewer.copySeed')}
                    aria-label={t('image.viewer.copySeedValue', { seed: String(img.seed) })}
                  >
                    {img.seed}
                    {copied === 'seed' ? <Check width={12} height={12} aria-hidden /> : <Copy width={12} height={12} aria-hidden />}
                  </button>
                </dd>
              </div>
              <div>
                <dt>{t('image.viewer.size')}</dt>
                <dd>
                  {img.width} × {img.height}
                </dd>
              </div>
              <div>
                <dt>{t('image.viewer.quality')}</dt>
                <dd>
                  {PRESET_LABEL[img.preset] ?? img.preset}
                  {img.steps ? (
                    <span className="specs__sub">
                      {' '}
                      ·{' '}
                      {img.steps_sampled && img.steps_sampled !== img.steps
                        ? t('image.viewer.stepsOf', { sampled: img.steps_sampled, steps: img.steps })
                        : t('common.unit.steps', { count: img.steps })}
                    </span>
                  ) : null}
                </dd>
              </div>
              <div>
                <dt>{t('image.viewer.duration')}</dt>
                <dd>{duration(secs)}</dd>
              </div>
              <div className="specs__wide">
                <dt>{t('image.viewer.model')}</dt>
                <dd>{img.model_name || MODEL_LABEL[img.preset] || '–'}</dd>
              </div>
              {engine && (
                <div className="specs__wide">
                  <dt>{t('image.viewer.engine')}</dt>
                  <dd>{engine}</dd>
                </div>
              )}
              {img.strength != null && img.art !== 'hochskalieren' && (
                <div>
                  <dt>{t('image.viewer.strength')}</dt>
                  <dd>
                    {strengthText(img.strength)} <span className="specs__sub">{t('image.viewer.strengthHint')}</span>
                  </dd>
                </div>
              )}
              {img.figuren && img.figuren.length > 0 && (
                <div>
                  <dt>{t('image.viewer.characters')}</dt>
                  <dd>{img.figuren.map((f) => `@${f}`).join(', ')}</dd>
                </div>
              )}
              <div className="specs__wide">
                <dt>{t('image.viewer.created')}</dt>
                <dd>{fullDate(img.created_at)}</dd>
              </div>
              <div className="specs__wide">
                <dt>{t('image.viewer.rating')}</dt>
                <dd>
                  <StarRating img={img} />
                </dd>
              </div>
            </dl>

            {editOpen ? (
              <EditPanel
                img={img}
                masking={masking}
                onMasking={(on) => {
                  setMasking(on)
                  if (on) setCompare(false)
                  if (!on) setPainted(false)
                }}
                painted={painted}
                brush={brush}
                onBrush={setBrush}
                mask={maskRef}
                onClose={closeEdit}
              />
            ) : (
              <div className="viewer__actions">
                {img.preset === 'entwurf' &&
                  canEdit &&
                  (finalId ? (
                    <button type="button" className="btn btn--primary btn--block" onClick={() => onOpenId(finalId)}>
                      <Maximize2 width={16} height={16} strokeWidth={1.75} aria-hidden />
                      {t('image.viewer.viewFinal', { sheet: finalImage?.sheet ?? '' })}
                    </button>
                  ) : (
                    <FinalAction
                      img={img}
                      handle={finalRef}
                      disabledLabel={existingFinal ? t('image.viewer.finalOrderedLabel', { sheet: existingFinal }) : null}
                    />
                  ))}
                <div className="viewer__actions-row">
                  <button type="button" className="btn btn--secondary" onClick={() => onUsePrompt(img)}>
                    <PencilLine width={15} height={15} strokeWidth={1.75} aria-hidden />
                    {t('image.viewer.usePrompt')}
                  </button>
                  <DownloadMenu img={img} />
                  {canEdit && editMode(status?.features) !== 'none' && (
                    <button ref={editButton} type="button" className="btn btn--secondary" onClick={() => setEditOpen(true)}>
                      <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />
                      {t('image.viewer.change')}
                    </button>
                  )}
                  {img.art !== 'hochskalieren' && !failed && <UpscaleMenu img={img} />}
                  {onDiscuss && status?.llm.vision && (
                    <>
                      <button
                        type="button"
                        className="btn btn--secondary"
                        disabled={discussing != null}
                        onClick={() => void discuss(false)}
                        aria-label={t('image.viewer.discussLabel')}
                        title={t('image.viewer.discussTitle')}
                      >
                        {discussing === 'chat' ? <Spinner size={14} /> : <MessageSquare width={15} height={15} strokeWidth={1.75} aria-hidden />}
                        {t('image.viewer.discuss')}
                      </button>
                      <button
                        type="button"
                        className="btn btn--secondary"
                        disabled={discussing != null}
                        onClick={() => void discuss(true)}
                        title={t('image.viewer.critiqueTitle')}
                      >
                        {discussing === 'kritik' ? <Spinner size={14} /> : <ScanSearch width={15} height={15} strokeWidth={1.75} aria-hidden />}
                        {t('image.viewer.critique')}
                      </button>
                    </>
                  )}
                  {img.preset === 'entwurf' && canEdit && !edited && (
                    <button
                      type="button"
                      className="btn btn--secondary"
                      disabled={variantsBusy}
                      onClick={variants}
                      title={t('image.viewer.variantsTitle')}
                    >
                      {variantsBusy ? <Spinner size={14} /> : <Grid2x2 width={15} height={15} strokeWidth={1.75} aria-hidden />}
                      {t('image.viewer.variants')}
                    </button>
                  )}
                </div>
                <button type="button" className="btn btn--ghost-danger btn--block" disabled={deleting} onClick={trash}>
                  {deleting ? <Spinner size={14} /> : <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />}
                  {t('image.viewer.toTrash')}
                </button>
              </div>
            )}
          </section>
        )}
      </div>

    </dialog>
  )
}
