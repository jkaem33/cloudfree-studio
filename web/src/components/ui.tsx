import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ButtonHTMLAttributes,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import { CircleAlert, LoaderCircle, RotateCw } from 'lucide-react'
import { t, useT } from '../i18n'

export function cx(...parts: (string | false | null | undefined)[]) {
  return parts.filter(Boolean).join(' ')
}

export const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)
/** The shortcut modifier in the UI language: "⌘" on the Mac, else "Ctrl" / "Strg". Read at render time. */
export function modKey(): string {
  return isMac ? '⌘' : t('common.key.ctrl')
}
/** @deprecated The modifier as of page load; use modKey() so it follows a language switch. */
export const MOD = modKey()

/**
 * Phone layout: up to 743px wide (iPad mini, Air and Pro portrait keep the sidebar),
 * plus phones held sideways (short and touch).
 */
export const PHONE_QUERY = '(max-width: 743px), (max-height: 500px) and (pointer: coarse)'
/** Touch keyboard and finger input: Return makes a new line, hover is not available. */
export const COARSE_QUERY = '(pointer: coarse)'

/** Opens the engine status popover ("Image engine") from anywhere; on the phone the shell opens the drawer first. */
export const ENGINE_SETTINGS_EVENT = 'studio:engine-settings'
/** The sidebar's ⌘ button opens the command palette (it lives in the shell). */
export const PALETTE_EVENT = 'studio:palette'
export function openPalette() {
  window.dispatchEvent(new CustomEvent(PALETTE_EVENT))
}
/** The sidebar's gear button and the palette open the settings page (it lives in the shell). */
export const SETTINGS_EVENT = 'studio:settings'
export function openSettings() {
  window.dispatchEvent(new CustomEvent(SETTINGS_EVENT))
}
/** Another area comes on the screen first. */
export const afterwards = (run: () => void) => requestAnimationFrame(() => requestAnimationFrame(run))

/**
 * A button that goes away takes the focus with it. Called before that; the answer brings the focus back to it, or to what
 * `next` finds when it is gone (`itself` false: always there). Nothing happens if there was none (WebKit gives a clicked
 * button no focus) or if it is somewhere else by then.
 */
export function keepFocus(next: () => HTMLElement | null | undefined, itself = true): () => void {
  const from = document.activeElement
  const nowhere = () => !document.activeElement || document.activeElement === document.body
  if (nowhere()) return () => {}
  const look = () => {
    for (const find of [() => (itself ? (from as HTMLElement) : null), next]) if (nowhere() || document.activeElement!.closest('[inert]')) find()?.focus({ preventScroll: true })
  }
  return () => afterwards(() => {
    look()
    // a dialog may still be closing, and takes its button along
    if (document.activeElement === from) afterwards(look)
  })
}

/** Opens the settings with this in their search field. */
export const SETTINGS_FIND_EVENT = 'studio:settings-find'
export function findSetting(query: string) {
  openSettings()
  window.dispatchEvent(new CustomEvent(SETTINGS_FIND_EVENT, { detail: query }))
}

/** The palette (⌘K) opens the "Operations" dialog of the sidebar footer through this event. */
export const BETRIEB_EVENT = 'studio:betrieb'
export function openBetrieb() {
  window.dispatchEvent(new CustomEvent(BETRIEB_EVENT))
}
export function openEngineSettings() {
  window.dispatchEvent(new CustomEvent(ENGINE_SETTINGS_EVENT))
}

/** Keeps something mounted for its exit animation: `closing` is true for `ms` after `open` turns false. */
export function usePresence(open: boolean, ms = 120): { mounted: boolean; closing: boolean } {
  const [mounted, setMounted] = useState(open)
  useEffect(() => {
    if (open) {
      setMounted(true)
      return
    }
    if (!mounted) return
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const t = window.setTimeout(() => setMounted(false), reduce ? 0 : ms)
    return () => window.clearTimeout(t)
  }, [open, mounted, ms])
  return { mounted: open || mounted, closing: !open && mounted }
}

/** The two cuts of the mark: body and bloom, on a 256 grid. The small cut sits on whole pixels at 16 and 32 px. */
export const BRAND_CUTS = {
  main: [
    'M98 201.5V232A6 6 0 0 0 104 238H152A6 6 0 0 0 158 232V167.5H173.5A49.5 49.5 0 0 0 223 118V96A17 17 0 0 0 189 96V118A15.5 15.5 0 0 1 158 118V48A30 30 0 0 0 98 48V152A15.5 15.5 0 0 1 67 152V120A17 17 0 0 0 33 120V152A49.5 49.5 0 0 0 82.5 201.5Z',
    'M185 47A21 21 0 1 1 227 47A21 21 0 1 1 185 47Z',
  ],
  small: [
    'M96 192V236A4 4 0 0 0 100 240H156A4 4 0 0 0 160 236V160H176A48 48 0 0 0 224 112V96A16 16 0 0 0 192 96V112A16 16 0 0 1 160 112V48A32 32 0 0 0 96 48V144A16 16 0 0 1 64 144V128A16 16 0 0 0 32 128V144A48 48 0 0 0 80 192Z',
    'M184 40A24 24 0 1 1 232 40A24 24 0 1 1 184 40Z',
  ],
} as const

/**
 * Brand mark "Cactus" (logo kit 2026-12-21): it thrives where there are no clouds, and the dot is its bloom and
 * the sun at once. Colours come from --brand and --brand-bloom, so it follows the light and dark theme. Below
 * 48 px the small cut is used.
 */
export function BrandMark({ size = 24, className }: { size?: number; className?: string }) {
  const [body, bloom] = BRAND_CUTS[size < 48 ? 'small' : 'main']
  return (
    <svg className={cx('brand__mark', className)} width={size} height={size} viewBox="0 0 256 256" aria-hidden focusable="false">
      <path fill="var(--brand)" d={body} />
      <path fill="var(--brand-bloom)" d={bloom} />
    </svg>
  )
}

interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  label: string
  children: ReactNode
  size?: 'sm' | 'md'
}

export function IconButton({ label, children, className, size = 'md', ...rest }: IconButtonProps) {
  return (
    <button type="button" aria-label={label} title={label} className={cx('icon-btn', `icon-btn--${size}`, className)} {...rest}>
      {children}
    </button>
  )
}

export function Spinner({ size = 16, label }: { size?: number; label?: string }) {
  return (
    <LoaderCircle
      className="spinner"
      width={size}
      height={size}
      aria-hidden={label ? undefined : true}
      aria-label={label}
      role={label ? 'img' : undefined}
    />
  )
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>
}

export interface SegmentOption<T extends string> {
  value: T
  label: ReactNode
  hint?: ReactNode
}

/**
 * Segmented control with a sliding thumb (same family as the Chat | Image switch).
 * Pointer changes slide over 200ms; arrow keys move it without a transition.
 */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
  size = 'md',
  name,
}: {
  options: SegmentOption<T>[]
  value: T
  onChange: (v: T) => void
  label: string
  size?: 'sm' | 'md'
  name: string
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([])
  const root = useRef<HTMLDivElement>(null)
  const [instant, setInstant] = useState(true)
  const idx = options.findIndex((o) => o.value === value)

  // place the thumb under the active option; options differ in width (inline durations)
  useLayoutEffect(() => {
    const el = refs.current[idx]
    const r = root.current
    if (!el || !r) return
    const place = () => {
      r.style.setProperty('--thumb-x', `${el.offsetLeft}px`)
      r.style.setProperty('--thumb-w', `${el.offsetWidth}px`)
    }
    place()
    const ro = new ResizeObserver(place)
    ro.observe(r)
    return () => ro.disconnect()
  })
  useEffect(() => {
    if (!instant) return
    const id = requestAnimationFrame(() => setInstant(false))
    return () => cancelAnimationFrame(id)
  }, [instant])

  const onKey = (e: React.KeyboardEvent) => {
    let next = -1
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (idx + 1) % options.length
    if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (idx - 1 + options.length) % options.length
    if (next >= 0) {
      e.preventDefault()
      setInstant(true)
      onChange(options[next].value)
      refs.current[next]?.focus()
    }
  }
  return (
    <div
      ref={root}
      role="radiogroup"
      aria-label={label}
      className={cx('seg', `seg--${size}`)}
      onKeyDown={onKey}
      data-name={name}
      data-instant={instant || undefined}
    >
      <span className="seg__thumb" aria-hidden />
      {options.map((o, i) => (
        <button
          key={o.value}
          ref={(el) => {
            refs.current[i] = el
          }}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          tabIndex={o.value === value ? 0 : -1}
          className={cx('seg__opt', o.value === value && 'is-on')}
          onClick={() => onChange(o.value)}
        >
          <span className="seg__label">{o.label}</span>
          {o.hint != null && <span className="seg__hint">{o.hint}</span>}
        </button>
      ))}
    </div>
  )
}

export function ErrorNote({
  children,
  onRetry,
  retryLabel,
}: {
  children: ReactNode
  onRetry?: () => void
  /** Default: "Try again" in the UI language. */
  retryLabel?: string
}) {
  const tr = useT()
  return (
    <div className="error-note" role="alert">
      <CircleAlert width={16} height={16} aria-hidden className="error-note__icon" />
      <div className="error-note__body">{children}</div>
      {onRetry && (
        <button type="button" className="btn btn--ghost btn--sm error-note__retry" onClick={onRetry}>
          <RotateCw width={14} height={14} aria-hidden />
          {retryLabel ?? tr('common.action.retry')}
        </button>
      )}
    </div>
  )
}

/** Confirmation dialog on the native <dialog> element: focus trap and Esc come for free. */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  cancelLabel,
  danger,
  busy,
  error,
  onConfirm,
  onCancel,
}: {
  open: boolean
  title: string
  children?: ReactNode
  confirmLabel: string
  /** Default: "Cancel" in the UI language. */
  cancelLabel?: string
  danger?: boolean
  busy?: boolean
  /** Shown inside the dialog: it sits above everything, a toast would be hidden behind it. */
  error?: string | null
  onConfirm: () => void
  onCancel: () => void
}) {
  const tr = useT()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref, open)
  const titleId = useId()
  const textId = useId()
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])
  return (
    <dialog
      ref={ref}
      className="confirm"
      aria-labelledby={titleId}
      aria-describedby={children ? textId : undefined}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onCancel()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onCancel()
      }}
    >
      <div className="confirm__box">
        <h2 id={titleId} className="confirm__title">
          {title}
        </h2>
        {children && (
          <div className="confirm__text" id={textId}>
            {children}
          </div>
        )}
        {error && <ErrorNote>{error}</ErrorNote>}
        <div className="confirm__actions">
          <button type="button" className="btn btn--secondary" onClick={onCancel} autoFocus>
            {cancelLabel ?? tr('common.action.cancel')}
          </button>
          <button
            type="button"
            className={cx('btn', danger ? 'btn--danger' : 'btn--primary')}
            onClick={onConfirm}
            disabled={busy}
          >
            {busy && <Spinner size={14} />}
            {confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  )
}

/* ---------- toasts ---------- */

export interface ToastAction {
  label: string
  onClick: () => void
  /** "Undo": ⌘Z outside text fields triggers the newest one, also after the toast left. */
  undo?: boolean
}

/** Appended to a trash toast: the keyboard way back (not on touch screens without keys). */
export function undoHint(): string {
  if (typeof window === 'undefined' || !window.matchMedia('(pointer: fine)').matches) return ''
  return t('common.key.undoHint', { keys: isMac ? '⌘Z' : `${t('common.key.ctrl')}+Z` })
}

interface Toast {
  id: number
  text: string
  tone: 'neutral' | 'error'
  action?: ToastAction
  key?: string
  leaving?: boolean
}

/** `key`: takes the place of the earlier message with this key instead of standing below it. */
type PushToast = (text: string, tone?: Toast['tone'], action?: ToastAction, key?: string) => void

const ToastContext = createContext<PushToast>(() => {})
const AnnounceContext = createContext<(text: string) => void>(() => {})
const ToastHostContext = createContext<React.Dispatch<React.SetStateAction<HTMLElement[]>>>(() => {})

export function useToast() {
  return useContext(ToastContext)
}

/** A short status for the screen reader only ("Message copied"), without a visible toast. */
export function useAnnounce() {
  return useContext(AnnounceContext)
}

/**
 * A modal <dialog> sits in the browser's top layer and makes the page behind it inert, so
 * toasts rendered in the page would be hidden and silent. A modal registers itself here
 * while open and the toasts render inside it instead. Dialogs open on top of each other, so the
 * hosts form a stack: when the image editor closes, the workspace below it takes over again.
 */
export function useToastHost(ref: React.RefObject<HTMLElement | null>, active = true) {
  const setHosts = useContext(ToastHostContext)
  useEffect(() => {
    // only while open: a closed <dialog> is display:none, toasts inside it would be invisible
    if (!active) return
    const el = ref.current
    if (!el) return
    setHosts((all) => [...all, el])
    return () => setHosts((all) => all.filter((x) => x !== el))
  }, [ref, setHosts, active])
}

const LEAVE_MS = 160

interface ToastTimer {
  remaining: number
  startedAt: number
  handle: number | null
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])
  const [hosts, setHosts] = useState<HTMLElement[]>([])
  const host = hosts.at(-1) ?? null
  const [srMsg, setSrMsg] = useState('')
  const seq = useRef(0)
  // the newest "Undo" stays reachable by ⌘Z for a while after its toast left
  const lastUndo = useRef<{ action: ToastAction; id: number; until: number } | null>(null)
  const timers = useRef(new Map<number, ToastTimer>())
  const paused = useRef(false)

  const remove = useCallback((id: number) => {
    const t = timers.current.get(id)
    if (t?.handle) window.clearTimeout(t.handle)
    timers.current.delete(id)
    setToasts((all) => all.map((x) => (x.id === id ? { ...x, leaving: true } : x)))
    window.setTimeout(() => setToasts((all) => all.filter((x) => x.id !== id)), LEAVE_MS)
  }, [])

  const arm = useCallback(
    (id: number) => {
      const t = timers.current.get(id)
      if (!t || paused.current) return
      t.startedAt = Date.now()
      t.handle = window.setTimeout(() => remove(id), t.remaining)
    },
    [remove],
  )

  const pauseAll = useCallback(() => {
    if (paused.current) return
    paused.current = true
    const now = Date.now()
    for (const t of timers.current.values()) {
      if (t.handle) window.clearTimeout(t.handle)
      t.handle = null
      t.remaining = Math.max(1200, t.remaining - (now - t.startedAt))
    }
  }, [])
  const resumeAll = useCallback(() => {
    if (!paused.current) return
    paused.current = false
    for (const id of timers.current.keys()) arm(id)
  }, [arm])

  // timers stop while the tab is hidden (iPad cover closed): the notice waits for the owner
  useEffect(() => {
    const onVis = () => (document.visibilityState === 'hidden' ? pauseAll() : resumeAll())
    document.addEventListener('visibilitychange', onVis)
    return () => document.removeEventListener('visibilitychange', onVis)
  }, [pauseAll, resumeAll])

  const push = useCallback<PushToast>(
    (text, tone = 'neutral', action, key) => {
      const id = ++seq.current
      setToasts((all) => {
        const t = key ? all.filter((x) => x.key !== key) : all
        // at most three; the oldest leaves without its own timer
        const keep = t.filter((x) => !x.leaving)
        for (const old of keep.slice(0, Math.max(0, keep.length - 2))) window.setTimeout(() => remove(old.id), 0)
        return [...t, { id, text, tone, action, key }]
      })
      const coarse = window.matchMedia('(pointer: coarse)').matches
      const base = action ? (coarse ? 10000 : 8000) : tone === 'error' ? 6000 : 3200
      // long sentences stay long enough to read them (about 60 ms per character)
      const ms = Math.max(base, 1500 + text.length * 60)
      if (action?.undo) lastUndo.current = { action, id, until: Date.now() + Math.max(ms, 30000) }
      timers.current.set(id, { remaining: ms, startedAt: Date.now(), handle: null })
      if (document.visibilityState === 'hidden') paused.current = true
      arm(id)
    },
    [arm, remove],
  )

  // ⌘Z / Ctrl+Z outside text fields: the newest "Undo" (painting in "Change …" takes it first)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== 'z') return
      if (e.defaultPrevented) return
      const t = e.target as HTMLElement | null
      if (t?.closest?.('textarea, input, select, [contenteditable]:not([contenteditable="false"])')) return
      const u = lastUndo.current
      if (!u || Date.now() > u.until) return
      e.preventDefault()
      lastUndo.current = null
      remove(u.id)
      u.action.onClick()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [remove])

  const announce = useCallback((text: string) => {
    // cleared first, so the same words twice in a row are spoken twice
    setSrMsg('')
    window.setTimeout(() => setSrMsg(text), 60)
  }, [])

  const renderToast = (t: Toast) => (
    <div
      key={t.id}
      className={cx('toast', t.tone === 'error' && 'toast--error', t.action && 'toast--action')}
      data-leaving={t.leaving || undefined}
    >
      {t.tone === 'error' && <CircleAlert width={16} height={16} aria-hidden />}
      <span className="toast__text">{t.text}</span>
      {t.action && (
        <button
          type="button"
          className="toast__btn"
          onClick={() => {
            if (lastUndo.current?.id === t.id) lastUndo.current = null
            remove(t.id)
            t.action?.onClick()
          }}
        >
          {t.action.label}
        </button>
      )}
    </div>
  )

  // two live regions: notes are polite, errors interrupt (role="alert")
  const stack = (
    <div
      className="toasts"
      onPointerEnter={pauseAll}
      onPointerLeave={resumeAll}
      onFocus={pauseAll}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) resumeAll()
      }}
    >
      <div className="toasts__list" role="status" aria-live="polite">
        {toasts.filter((t) => t.tone !== 'error').map(renderToast)}
      </div>
      <div className="toasts__list" role="alert">
        {toasts.filter((t) => t.tone === 'error').map(renderToast)}
      </div>
      {/* inside the stack, so it moves into an open modal with it (the page behind is inert) */}
      <div className="sr-only" role="status" aria-live="polite">
        {srMsg}
      </div>
    </div>
  )
  return (
    <ToastContext.Provider value={push}>
      <AnnounceContext.Provider value={announce}>
        <ToastHostContext.Provider value={setHosts}>
          {children}
          {host ? createPortal(stack, host) : stack}
        </ToastHostContext.Provider>
      </AnnounceContext.Provider>
    </ToastContext.Provider>
  )
}

/* ---------- hooks ---------- */

/**
 * Toasts sit above the composer docked at the bottom (they would cover its chips and their
 * focus ring): the composer's distance from the window's bottom edge goes into --composer-h.
 */
export function useToastClearance(ref: React.RefObject<HTMLElement | null>, active: boolean, layoutKey?: unknown) {
  useEffect(() => {
    const el = ref.current
    if (!active || !el) return
    const root = document.documentElement
    const measure = () => {
      const r = el.getBoundingClientRect()
      // a centred composer (empty chat, first image) leaves the bottom free
      if (r.height > 0 && window.innerHeight - r.bottom < 64)
        root.style.setProperty('--composer-h', `${Math.round(window.innerHeight - r.top)}px`)
      else root.style.removeProperty('--composer-h')
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    window.addEventListener('resize', measure)
    // with the first message it slides down from the centre: only at its end it is where it stays
    let gone = false
    void Promise.allSettled((el.getAnimations?.() ?? []).map((a) => a.finished)).then(() => { if (!gone) measure() })
    return () => {
      gone = true
      ro.disconnect()
      window.removeEventListener('resize', measure)
      root.style.removeProperty('--composer-h')
    }
  }, [ref, active, layoutKey])
}

export function useMediaQuery(q: string): boolean {
  const [match, setMatch] = useState(() => typeof window !== 'undefined' && window.matchMedia(q).matches)
  useEffect(() => {
    const m = window.matchMedia(q)
    const on = () => setMatch(m.matches)
    on()
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [q])
  return match
}

/** Re-render every `ms` while `active`. Returns Date.now() of the last tick. */
export function useNow(active: boolean, ms = 1000): number {
  const [now, setNow] = useState(() => Date.now())
  // refresh before paint, so the first frame after activation never shows an old time
  useLayoutEffect(() => {
    if (active) setNow(Date.now())
  }, [active])
  useEffect(() => {
    if (!active) return
    const t = window.setInterval(() => setNow(Date.now()), ms)
    return () => window.clearInterval(t)
  }, [active, ms])
  return now
}

/* Enterprise: the Mac app cancels every copy, so nothing leaves the encrypted volume. */
let copyOff = false
const copyListeners = new Set<() => void>()
export function setCopyOff(off: boolean) {
  if (off === copyOff) return
  copyOff = off
  for (const listener of copyListeners) listener()
}
export const copyAllowed = () => !copyOff
/** False in Enterprise: buttons and menu entries that copy are not shown then. */
export function useCopyAllowed(): boolean {
  return useSyncExternalStore(
    (listener) => {
      copyListeners.add(listener)
      return () => void copyListeners.delete(listener)
    },
    copyAllowed,
    () => true,
  )
}

/** Copies text; true only if it really is on the clipboard. `html`: the same for programs that keep formatting. */
export async function copyText(text: string, html?: string): Promise<boolean> {
  if (copyOff) return false
  try {
    if (html && typeof ClipboardItem !== 'undefined') {
      const as = (type: string, value: string) => ({ [type]: new Blob([value], { type }) })
      await navigator.clipboard.write([new ClipboardItem({ ...as('text/plain', text), ...as('text/html', html) })])
    } else await navigator.clipboard.writeText(text)
    return true
  } catch {
    // Clipboard API needs a secure context; LAN over http is not one.
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    // execCommand answers true even if a listener cancelled the copy: watch the event itself
    let copied = false
    const watch = (e: ClipboardEvent) => {
      copied = !e.defaultPrevented
      if (!copied || !html || !e.clipboardData) return
      e.clipboardData.setData('text/plain', text)
      e.clipboardData.setData('text/html', html)
      e.preventDefault()
    }
    window.addEventListener('copy', watch)
    let ok: boolean
    try {
      ok = document.execCommand('copy')
    } catch {
      ok = false
    }
    window.removeEventListener('copy', watch)
    ta.remove()
    return ok && copied
  }
}
