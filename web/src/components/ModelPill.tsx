import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { ChevronDown, Clock } from 'lucide-react'
import { ApiError } from '../api/client'
import { errorText, useStudio } from '../state/studio'
import type { StreamState } from '../state/chats'
import type { LlmStatus } from '../api/types'
import { cx, ErrorNote, Spinner, useNow, usePresence, useToast } from './ui'

type Holder = 'none' | 'text' | 'text-loading' | 'image' | 'unknown'

interface PillState {
  holder: Holder
  tone: 'ok' | 'busy' | 'wait' | 'idle' | 'err'
  label: string
  short: string
}

function derive(
  connection: ReturnType<typeof useStudio>['connection'],
  status: ReturnType<typeof useStudio>['status'],
  stream: StreamState | null,
  mode: 'chat' | 'bild',
): PillState {
  if (connection === 'offline') return { holder: 'unknown', tone: 'err', label: 'Server nicht erreichbar', short: 'Offline' }
  if (!status) return { holder: 'unknown', tone: 'idle', label: 'Verbinde …', short: 'Verbinde' }
  const name = 'Qwen3.6'
  if (status.workbench === 'bild') {
    const chatWaits = stream?.phase === 'waiting' || stream?.phase === 'sending'
    return {
      holder: 'image',
      // amber only when something actually waits; an image job alone is ordinary work
      tone: chatWaits ? 'wait' : 'busy',
      label: chatWaits ? 'Bildmodell aktiv · Chat wartet' : 'Bildmodell aktiv · Qwen pausiert',
      short: chatWaits ? 'Chat wartet' : 'Bild aktiv',
    }
  }
  // one grammar in both modes: the bar and the label name whatever holds the memory.
  // Engine readiness lives in the sidebar footer only.
  switch (status.llm.state) {
    case 'loading':
      return { holder: 'text-loading', tone: 'wait', label: `${name} wird geladen`, short: 'Lädt' }
    case 'generating':
      return { holder: 'text', tone: 'busy', label: `${name} antwortet`, short: 'Antwortet' }
    case 'ready':
      return { holder: 'text', tone: 'ok', label: `${name} bereit`, short: 'Bereit' }
    default:
      // nothing loaded: in Chat the next message loads Qwen, in Bild the memory is simply free
      return mode === 'bild'
        ? { holder: 'none', tone: 'idle', label: 'Speicher frei', short: 'Frei' }
        : { holder: 'none', tone: 'idle', label: `${name} · ruht`, short: 'Ruht' }
  }
}

const LLM_STATE: Record<string, string> = {
  unloaded: 'nicht geladen',
  loading: 'wird geladen',
  ready: 'geladen, bereit',
  generating: 'schreibt gerade',
}

/** "in ~12 min" / "in unter 1 min" until the planned auto-unload (minute steps, rounded). */
function untilText(unloadAt: string, now: number): string | null {
  const at = Date.parse(unloadAt)
  if (Number.isNaN(at)) return null
  const ms = at - now
  if (ms < 60_000) return 'in unter 1 min'
  return `in ~${Math.max(1, Math.round(ms / 60_000))} min`
}

/** The muted line under Qwen's state: when it unloads, why it cannot, or why it did. */
function llmHint(llm: LlmStatus, now: number): string | null {
  const minutes = llm.idle_unload_minutes
  // STUDIO_LLM_IDLE_MINUTES may be fractional (e.g. 2.5): German decimal comma
  const n = minutes != null ? minutes.toLocaleString('de-DE', { maximumFractionDigits: 1 }) : null
  switch (llm.state) {
    case 'generating':
      return 'Qwen antwortet gerade.'
    case 'loading':
      return 'Qwen lädt gerade.'
    case 'ready': {
      if (minutes === 0) return 'Bleibt geladen, bis du entlädst oder ein Bild startest.'
      const until = llm.unload_at ? untilText(llm.unload_at, now) : null
      if (until) return `Entlädt sich automatisch ${until}`
      // held for work (e.g. a chat title) or an older server: no countdown to show
      return minutes ? `Entlädt sich nach ${n} min ohne Nutzung.` : null
    }
    default:
      if (llm.last_unload_reason === 'leerlauf') {
        return minutes
          ? `Nach ${n} min ohne Nutzung entladen. Lädt bei der nächsten Nachricht neu.`
          : 'Ohne Nutzung entladen. Lädt bei der nächsten Nachricht neu.'
      }
      if (llm.last_unload_reason === 'manuell') return 'Entladen. Lädt bei der nächsten Nachricht neu.'
      return null
  }
}

/** Who holds the memory right now: the image job, a loaded Qwen, or nobody. */
function memoryHolder(status: ReturnType<typeof useStudio>['status']): 'image' | 'text' | 'none' {
  if (!status) return 'none'
  if (status.workbench === 'bild') return 'image'
  return ['ready', 'generating', 'loading'].includes(status.llm.state) ? 'text' : 'none'
}

/**
 * The label swaps with a short cross-fade (old text leaves upward, new rises in) and the
 * pill eases to the new width, so the right-anchored pill never jumps. Mounting or a mode
 * switch with the same label plays nothing.
 */
function PillLabel({ text }: { text: string }) {
  const [shown, setShown] = useState(text)
  const [leaving, setLeaving] = useState<string | null>(null)
  const [width, setWidth] = useState<number | null>(null)
  const sizer = useRef<HTMLSpanElement>(null)
  const shownRef = useRef(text)
  const timer = useRef<number | undefined>(undefined)
  const measuring = useRef(false)

  useLayoutEffect(() => {
    if (text === shownRef.current) return
    const from = sizer.current?.getBoundingClientRect().width ?? null
    setLeaving(shownRef.current)
    shownRef.current = text
    setShown(text)
    setWidth(from)
    measuring.current = true
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setLeaving(null), 220)
  }, [text])
  useEffect(() => () => window.clearTimeout(timer.current), [])

  // after the new text renders in the sizer, ease to its width
  useLayoutEffect(() => {
    if (width == null || !sizer.current || !measuring.current) return
    measuring.current = false
    const to = sizer.current.getBoundingClientRect().width
    if (Math.abs(to - width) < 0.5) {
      setWidth(null)
      return
    }
    const id = requestAnimationFrame(() => setWidth(to))
    return () => cancelAnimationFrame(id)
  }, [shown, width])

  return (
    <span
      className="pill__label"
      style={width != null ? { width } : undefined}
      onTransitionEnd={(e) => {
        if (e.propertyName === 'width') setWidth(null)
      }}
    >
      <span className="pill__sizer" ref={sizer} aria-hidden>
        {shown}
      </span>
      {leaving && (
        <span key={`out-${leaving}`} className="pill__text is-leaving" aria-hidden>
          {leaving}
        </span>
      )}
      <span key={shown} className={cx('pill__text', leaving && 'is-entering')}>
        {shown}
      </span>
    </span>
  )
}

/**
 * Signature element: the memory handoff. A small meter stands for the Mac's 32 GB;
 * the block that fills it is whichever model holds the memory, and it changes hands
 * (and width) whenever the workbench does, so "one model at a time" is visible.
 */
export function ModelPill({
  stream,
  compact,
  mode = 'chat',
}: {
  stream: StreamState | null
  compact?: boolean
  mode?: 'chat' | 'bild'
}) {
  const { connection, status, unloadLlm } = useStudio()
  const toast = useToast()
  const s = derive(connection, status, stream, mode)
  const [open, setOpen] = useState(false)
  const { mounted, closing } = usePresence(open, 120)
  const wrap = useRef<HTMLDivElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const popId = useId()
  const hintId = useId()
  const [unloading, setUnloading] = useState(false)
  // busy: a 409 (Qwen is working), which is a wait, not a failure
  const [unloadError, setUnloadError] = useState<{ text: string; busy: boolean } | null>(null)
  const llm = status?.llm ?? null
  const llmState = llm?.state
  // the countdown only ticks while someone can see it
  const now = useNow(open && llmState === 'ready' && !!llm?.unload_at, 10_000)

  // a stale 409 goes away once Qwen's state moves on, the popover closes, or the idle clock
  // restarts (a new unload_at means nothing holds Qwen any more)
  useEffect(() => {
    setUnloadError(null)
  }, [llmState, llm?.unload_at, open])

  const unload = async () => {
    if (unloading || llmState !== 'ready') return
    setUnloading(true)
    setUnloadError(null)
    try {
      await unloadLlm()
      toast('Qwen entladen – ~20 GB frei.')
      // the button is gone now: keep keyboard focus inside the popover
      pop.current?.focus()
    } catch (err) {
      setUnloadError({ text: errorText(err), busy: err instanceof ApiError && err.status === 409 })
    } finally {
      setUnloading(false)
    }
  }

  useEffect(() => {
    if (!open) return
    requestAnimationFrame(() => pop.current?.focus())
    const onDown = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false)
        wrap.current?.querySelector('button')?.focus()
      }
    }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const text = compact ? s.short : s.label
  const holder = memoryHolder(status)
  const imageState = !status ? '–' : status.workbench === 'bild' ? 'rechnet' : 'nicht geladen'
  const hint = llm ? llmHint(llm, now) : null
  // the button exists whenever Qwen sits in memory; it can only act while Qwen is idle
  const canShowUnload = llmState === 'ready' || llmState === 'generating' || llmState === 'loading'
  const unloadBlocked = llmState !== 'ready' || unloading

  return (
    <div className="pill-wrap" ref={wrap}>
      <button
        type="button"
        className={cx('pill', `pill--${s.tone}`)}
        aria-expanded={open}
        aria-controls={popId}
        aria-label={`Modellstatus: ${s.label}. Details anzeigen`}
        onClick={() => setOpen((o) => !o)}
      >
        <span className={cx('mem', `mem--${s.holder}`, `mem--${s.tone}`)} aria-hidden>
          <span className="mem__block" />
        </span>
        <PillLabel text={text} />
        <ChevronDown className="pill__chev" width={14} height={14} aria-hidden />
      </button>
      <span className="sr-only" aria-live="polite">
        {s.label}
      </span>
      {mounted && (
        <div
          ref={pop}
          className="pop pill-pop"
          id={popId}
          role="dialog"
          aria-label="Arbeitsspeicher und Modelle"
          tabIndex={-1}
          data-closing={closing || undefined}
        >
          <div className="mem-track__head">
            <p className="pop__title">Arbeitsspeicher</p>
            <span className="mem-track__total">32 GB</span>
          </div>
          <div className={cx('mem-track', `mem-track--${holder}`)} aria-hidden>
            <span className="mem-track__fill" />
          </div>
          <dl className="mem-legend">
            <div className={cx('mem-legend__llm', holder === 'text' && 'is-holder', canShowUnload && 'has-action')}>
              <dt>
                <span className="mem-legend__swatch mem-legend__swatch--text" aria-hidden />
                Qwen3.6 · ~20 GB
              </dt>
              <dd>
                {status ? LLM_STATE[status.llm.state] ?? status.llm.state : '–'}
                {hint && (
                  <span className="mem-legend__hint" id={hintId}>
                    {hint}
                  </span>
                )}
                {canShowUnload && (
                  <button
                    type="button"
                    className="btn btn--secondary btn--xs mem-legend__act"
                    aria-disabled={unloadBlocked || undefined}
                    aria-describedby={hint ? hintId : undefined}
                    aria-busy={unloading || undefined}
                    title={llmState === 'ready' ? 'Gibt ~20 GB Arbeitsspeicher frei' : undefined}
                    onClick={unload}
                  >
                    {unloading && <Spinner size={12} />}
                    Entladen
                  </button>
                )}
              </dd>
            </div>
            <div className={cx(holder === 'image' && 'is-holder')}>
              <dt>
                <span className="mem-legend__swatch mem-legend__swatch--image" aria-hidden />
                Bildmodell · ~16 GB
              </dt>
              <dd>{imageState}</dd>
            </div>
          </dl>
          {unloadError &&
            (unloadError.busy ? (
              <p className="pill-pop__wait" role="alert">
                <Clock width={14} height={14} aria-hidden className="pill-pop__wait-icon" />
                {unloadError.text}
              </p>
            ) : (
              <ErrorNote>{unloadError.text}</ErrorNote>
            ))}
          <p className="pop__note">
            Beide Modelle passen nicht gleichzeitig in den Speicher. Vor jedem Bildauftrag entlädt Studio Qwen und lädt es
            bei der nächsten Nachricht wieder.
          </p>
        </div>
      )}
    </div>
  )
}
