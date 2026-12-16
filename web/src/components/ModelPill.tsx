import { useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { ChevronDown, Clock } from 'lucide-react'
import { api, ApiError } from '../api/client'
import { errorText, useStudio } from '../state/studio'
import type { StreamState } from '../state/chats'
import type { LlmStatus, MemoryView } from '../api/types'
import { bytes } from './Betrieb'
import { cx, ErrorNote, Spinner, useNow, usePresence, useToast } from './ui'

type Holder = 'none' | 'text' | 'text-loading' | 'image' | 'unknown'

interface PillState {
  holder: Holder
  tone: 'ok' | 'busy' | 'wait' | 'idle' | 'err'
  label: string
  short: string
  /** Quiet addition after the label (not animated): "· entlädt in 12 min". */
  sub?: string | null
}

function derive(
  connection: ReturnType<typeof useStudio>['connection'],
  status: ReturnType<typeof useStudio>['status'],
  stream: StreamState | null,
  mode: 'chat' | 'bild',
  now: number,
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
    case 'ready': {
      // "Qwen bereit · entlädt in 12 min": the label says which model, the sub when it goes
      const until = status.llm.unload_at ? minutesUntil(status.llm.unload_at, now) : null
      return {
        holder: 'text',
        tone: 'ok',
        label: 'Qwen bereit',
        short: 'Qwen bereit',
        sub: until == null ? null : until < 1 ? 'entlädt gleich' : `entlädt in ${until} min`,
      }
    }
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

/** Whole minutes until the planned auto-unload (0 = under a minute); null when unknown. */
function minutesUntil(unloadAt: string, now: number): number | null {
  const at = Date.parse(unloadAt)
  if (Number.isNaN(at)) return null
  return Math.max(0, Math.round((at - now) / 60_000))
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

  // Fallback: in a hidden window or background tab neither rAF nor transitionend fire, and a stuck
  // width would clip the new label ("Qwen3.6 · r"). Whatever happens, let go after the ease.
  useEffect(() => {
    if (width == null) return
    const t = window.setTimeout(() => setWidth(null), 600)
    return () => window.clearTimeout(t)
  }, [width])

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
  const [open, setOpen] = useState(false)
  // the countdown in the pill: once a minute is enough
  const pillNow = useNow(status?.llm.state === 'ready' && !!status?.llm.unload_at, 30_000)
  const s = derive(connection, status, stream, mode, pillNow)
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

  // real numbers while the popover is open: measured every 4 s (Activity Monitor's footprint)
  const [mem, setMem] = useState<MemoryView | null>(null)
  const [memFailed, setMemFailed] = useState(false)
  const workbench = status?.workbench
  useEffect(() => {
    if (!open) return
    const ctrl = new AbortController()
    const load = async () => {
      try {
        const m = await api.memory(ctrl.signal)
        setMem(m)
        setMemFailed(false)
      } catch {
        if (!ctrl.signal.aborted) setMemFailed(true)
      }
    }
    void load()
    const id = window.setInterval(load, 4000)
    return () => {
      ctrl.abort()
      window.clearInterval(id)
    }
    // a model coming or going changes the picture: measure again right away
  }, [open, llmState, workbench])

  const unload = async () => {
    if (unloading || llmState !== 'ready') return
    setUnloading(true)
    setUnloadError(null)
    try {
      await unloadLlm()
      toast('Qwen entladen. Der Speicher ist wieder frei.')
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
        aria-label={`Modellstatus: ${s.label}${s.sub ? `, ${s.sub}` : ''}. Details anzeigen`}
        onClick={() => setOpen((o) => !o)}
      >
        <span className={cx('mem', `mem--${s.holder}`, `mem--${s.tone}`)} aria-hidden>
          <span className="mem__block" />
        </span>
        <PillLabel text={text} />
        {s.sub && !compact && <span className="pill__sub">· {s.sub}</span>}
        <ChevronDown className="pill__chev" width={14} height={14} aria-hidden />
      </button>
      {/* the chat says its own phases ("Qwen schreibt"); here only what the chat does not say */}
      <span className="sr-only" aria-live="polite">
        {s.holder === 'image' || s.tone === 'err' ? s.label : ''}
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
          <MemoryPanel
            mem={mem}
            failed={memFailed}
            status={status}
            hint={hint}
            hintId={hintId}
            unloadButton={
              canShowUnload ? (
                <button
                  type="button"
                  className="btn btn--secondary btn--xs mem-legend__act"
                  aria-disabled={unloadBlocked || undefined}
                  aria-describedby={hint ? hintId : undefined}
                  aria-busy={unloading || undefined}
                  title={llmState === 'ready' ? 'Gibt den Speicher von Qwen frei' : undefined}
                  onClick={unload}
                >
                  {unloading && <Spinner size={12} />}
                  Jetzt entladen
                </button>
              ) : null
            }
          />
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
            Qwen und das Bildmodell rechnen nie gleichzeitig. Vor jedem Bildauftrag entlädt Cloudfree Studio Qwen und lädt es bei der
            nächsten Nachricht wieder. Gemessen wie in der Aktivitätsanzeige.
          </p>
        </div>
      )}
    </div>
  )
}

type Segment = { key: string; label: string; bytes: number | null; tone: string; state?: string; holder?: boolean }

/**
 * The memory as measured: one bar for the Mac's RAM, split into Qwen (inside Studio's own
 * process), the image engine while it renders, the helper model, other apps, and what is free.
 */
function MemoryPanel({
  mem,
  failed,
  status,
  hint,
  hintId,
  unloadButton,
}: {
  mem: MemoryView | null
  failed: boolean
  status: ReturnType<typeof useStudio>['status']
  hint: string | null
  hintId: string
  unloadButton: ReactNode
}) {
  const llmState = status?.llm.state ?? 'unloaded'
  const qwenLoaded = llmState === 'ready' || llmState === 'generating' || llmState === 'loading'
  const helperThere = !!status?.helper && status.helper.state !== 'fehlt'
  const studioBytes = mem?.studio.bytes ?? null
  const qwenBytes = qwenLoaded ? studioBytes : null
  // without Qwen, Studio itself is a few hundred MB: it counts with the other apps
  const others = mem?.others != null ? mem.others + (!qwenLoaded && studioBytes ? studioBytes : 0) : null
  const total = mem?.total ?? null
  const free = mem?.available ?? null
  const engineBytes = mem?.engine?.bytes ?? null
  const helperBytes = mem?.helper?.bytes ?? null
  // Whisper only shows while it sits in memory (a few minutes after dictating)
  const diktatBytes = mem?.diktat?.bytes ?? null
  const vision = status?.llm.mode === 'vision' && qwenLoaded
  const segments: Segment[] = [
    {
      key: 'qwen',
      label: 'Qwen3.6',
      bytes: qwenBytes,
      tone: 'text',
      state: status ? `${LLM_STATE[llmState] ?? llmState}${vision ? ' · mit Bildverständnis' : ''}` : '–',
      holder: qwenLoaded,
    },
    {
      key: 'bild',
      label: 'Bildmodell',
      bytes: engineBytes,
      tone: 'image',
      state: status?.workbench === 'bild' ? (engineBytes != null ? 'rechnet' : 'wird geladen') : 'nicht geladen',
      holder: status?.workbench === 'bild',
    },
    ...(helperThere
      ? [
          {
            key: 'helfer',
            label: 'Helfer · Qwen3.5 4B',
            bytes: helperBytes,
            tone: 'helper',
            state: status?.helper?.state === 'unloaded' || !mem?.helper ? 'nicht geladen' : 'geladen',
            holder: !!mem?.helper,
          },
        ]
      : []),
    ...(mem?.diktat
      ? [
          {
            key: 'diktat',
            label: 'Diktat · Whisper',
            bytes: diktatBytes,
            tone: 'helper',
            state: status?.diktat?.state === 'busy' ? 'schreibt ab' : 'geladen',
            holder: true,
          },
        ]
      : []),
    ...(mem?.leerlauf
      ? [
          {
            // idle-time work: image descriptions and/or the embedding model for your folders
            key: 'leerlauf',
            label: `Leerlauf · ${mem.leerlauf.models.join(' und ')}`,
            bytes: mem.leerlauf.bytes,
            tone: 'helper',
            state:
              status?.leerlauf?.beschreiben.state === 'arbeitet' || status?.leerlauf?.wissen.state === 'arbeitet' ? 'arbeitet' : 'geladen',
            holder: true,
          },
        ]
      : []),
    { key: 'andere', label: 'Andere Apps und macOS', bytes: others, tone: 'others' },
  ]
  const pct = (b: number | null) => (b != null && total ? Math.max(0, Math.min(100, (b / total) * 100)) : 0)
  const pressure = mem?.pressure === 'kritisch' ? 'kritisch' : mem?.pressure === 'erhoeht' ? 'erhöht' : mem?.pressure ? 'normal' : null
  const swap = mem?.swap_used && mem.swap_used > 64 * 1024 * 1024 ? mem.swap_used : null
  return (
    <>
      <div className="mem-track__head">
        <p className="pop__title">Arbeitsspeicher</p>
        <span className="mem-track__total">{total ? `${Math.round(total / 1024 ** 3)} GB` : '32 GB'}</span>
      </div>
      <div
        className={cx('mem-bar', !mem && 'is-loading')}
        role="img"
        aria-label={
          mem && total
            ? `${bytes(free)} von ${bytes(total)} frei${qwenBytes ? `, Qwen belegt ${bytes(qwenBytes)}` : ''}${engineBytes ? `, Bildmodell ${bytes(engineBytes)}` : ''}`
            : 'Speicher wird gemessen'
        }
      >
        {segments.map((seg) =>
          seg.bytes ? (
            <span key={seg.key} className={`mem-bar__seg mem-bar__seg--${seg.tone}`} style={{ '--w': `${pct(seg.bytes)}%` } as CSSProperties} />
          ) : null,
        )}
      </div>
      <dl className="mem-legend">
        {segments.map((seg) => (
          <div
            key={seg.key}
            className={cx(seg.key === 'qwen' && 'mem-legend__llm', seg.holder && 'is-holder', seg.key === 'qwen' && !!unloadButton && 'has-action')}
          >
            <dt>
              <span className={`mem-legend__swatch mem-legend__swatch--${seg.tone}`} aria-hidden />
              {seg.label}
              <span className="mem-legend__bytes">{seg.bytes != null ? bytes(seg.bytes) : seg.key === 'andere' && !mem ? '…' : ''}</span>
            </dt>
            {seg.state && (
              <dd>
                {seg.state}
                {seg.key === 'qwen' && hint && (
                  <span className="mem-legend__hint" id={hintId}>
                    {hint}
                  </span>
                )}
                {seg.key === 'qwen' && unloadButton}
              </dd>
            )}
          </div>
        ))}
        <div className="mem-legend__free">
          <dt>
            <span className="mem-legend__swatch mem-legend__swatch--free" aria-hidden />
            Frei
            <span className="mem-legend__bytes">{free != null ? bytes(free) : mem ? '–' : '…'}</span>
          </dt>
          {(pressure || swap) && (
            <dd className={cx(pressure && pressure !== 'normal' && 'is-warn')}>
              {pressure ? `Speicherdruck ${pressure}` : null}
              {pressure && swap ? ' · ' : null}
              {swap ? `Auslagerung ${bytes(swap)}` : null}
            </dd>
          )}
        </div>
      </dl>
      {failed && !mem && <p className="mem-legend__fail">Speicher gerade nicht messbar.</p>}
    </>
  )
}
