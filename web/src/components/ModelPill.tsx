import { useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { Check, ChevronDown, Clock } from 'lucide-react'
import { api, ApiError } from '../api/client'
import { MODELS_EVENT, errorText, useStudio } from '../state/studio'
import type { StreamState } from '../state/chats'
import { modelsApi, type ModelEvent } from '../api/models'
import type { LlmStatus, MemoryView } from '../api/types'
import { bytes } from './Operations'
import { cx, ErrorNote, Spinner, useNow, usePresence, useToast } from './ui'
import { formatList, t, useT } from '../i18n'
import { openModelsPage, useModelList } from '../state/models'
import { formatPercent, jobFraction, loadedModelName, shortModelName } from '../lib/models'
import { cpuReasonText, isMacUI } from '../lib/platform'
import { useFolded } from '../lib/chatView'
import '../styles/models.css'

type Holder = 'none' | 'text' | 'text-loading' | 'image' | 'unknown'

interface PillState {
  holder: Holder
  tone: 'ok' | 'busy' | 'wait' | 'idle' | 'err'
  label: string
  short: string
  /** What the model does right now, for the tooltip and the spoken name: the pill itself only says it when somebody has to wait. */
  state?: string
  /** Quiet addition after the label (not animated): the chat runs on the processor. */
  sub?: string | null
}

function derive(
  connection: ReturnType<typeof useStudio>['connection'],
  status: ReturnType<typeof useStudio>['status'],
  stream: StreamState | null,
  mode: 'chat' | 'bild',
): PillState {
  if (connection === 'offline') return { holder: 'unknown', tone: 'err', label: t('chat.pill.offline'), short: t('chat.pill.offlineShort') }
  if (!status) return { holder: 'unknown', tone: 'idle', label: t('chat.pill.connecting'), short: t('chat.pill.connectingShort') }
  // the active chat model; where there is little room its family and size ("Qwen3.6 35B")
  const name = loadedModelName(status) || t('chat.memory.chatModel')
  const brief = shortModelName(name)
  if (status.workbench === 'bild') {
    const chatWaits = stream?.phase === 'waiting' || stream?.phase === 'sending'
    const clip = status.workbench_clip
    return {
      holder: 'image',
      // amber only when something actually waits; an image job alone is ordinary work
      tone: chatWaits ? 'wait' : 'busy',
      label: chatWaits ? t(clip ? 'chat.pill.clipChatWaits' : 'chat.pill.imageChatWaits') : t(clip ? 'chat.pill.clipWorks' : 'chat.pill.imageQwenPaused'),
      short: chatWaits ? t('chat.pill.chatWaitsShort') : t(clip ? 'chat.pill.clipShort' : 'chat.pill.imageShort'),
    }
  }
  // one grammar in both modes: the bar and the label name whatever holds the memory.
  // Engine readiness lives in the sidebar footer only.
  switch (status.llm.state) {
    case 'loading':
      return { holder: 'text-loading', tone: 'wait', label: t('chat.pill.loading', { name }), short: t('chat.pill.loadingShort') }
    case 'generating':
      return { holder: 'text', tone: 'busy', label: name, short: brief, state: t('chat.pill.generating') }
    case 'ready':
      return { holder: 'text', tone: 'ok', label: name, short: brief, state: t('chat.pill.ready'), sub: status.llm.cpu_reason ? t('platform.cpu.pill') : null }
    default:
      // a fresh install without any chat model: say so (the popover links to the Models page)
      if (mode === 'chat' && status.models?.needs_setup && !status.models.active_chat)
        return { holder: 'none', tone: 'wait', label: t('models.pill.missing'), short: t('models.pill.missingShort') }
      if (mode === 'chat' && status.models?.choose_chat)
        return { holder: 'none', tone: 'wait', label: t('models.pill.choose'), short: t('models.pill.chooseShort') }
      if (mode === 'chat' && status.models?.drive_missing)
        return { holder: 'none', tone: 'wait', label: t('backup.drive.summary'), short: t('backup.drive.summary') }
      // nothing loaded: in Chat the next message loads the model, in Image mode the memory is simply free
      return mode === 'bild'
        ? { holder: 'none', tone: 'idle', label: t('chat.pill.memoryFree'), short: t('chat.pill.memoryFreeShort') }
        : { holder: 'none', tone: 'idle', label: name, short: brief, state: t('chat.pill.resting') }
  }
}

/** Qwen's state in the memory legend; unknown states show as they come from the server. */
function llmStateText(state: string): string {
  switch (state) {
    case 'unloaded':
      return t('chat.llmState.unloaded')
    case 'loading':
      return t('chat.llmState.loading')
    case 'ready':
      return t('chat.llmState.ready')
    case 'generating':
      return t('chat.llmState.generating')
    default:
      return state
  }
}

/** When the model leaves the memory by itself (minute steps, rounded). */
function untilText(unloadAt: string, now: number): string | null {
  const at = Date.parse(unloadAt)
  if (Number.isNaN(at)) return null
  const ms = at - now
  if (ms < 60_000) return t('chat.llmHint.unloadsUnderMinute')
  return t('chat.llmHint.unloadsIn', { n: Math.max(1, Math.round(ms / 60_000)) })
}

/** The muted line under Qwen's state: when it unloads, why it cannot, or why it did. */
function llmHint(llm: LlmStatus, now: number): string | null {
  const minutes = llm.idle_unload_minutes
  // STUDIO_LLM_IDLE_MINUTES may be fractional (e.g. 2.5): decimal mark of the UI language
  const n = minutes != null ? Math.round(minutes * 10) / 10 : null
  // "absturz" (the llama.cpp child died) and "wechsel" (model switched) are newer reasons
  const reason = llm.last_unload_reason as string | null | undefined
  switch (llm.state) {
    case 'generating':
      return t('chat.llmHint.generating')
    case 'loading':
      return t('chat.llmHint.loading')
    case 'ready': {
      // first the time: a model loaded only because somebody typed goes even with the idle rule off
      const until = llm.unload_at ? untilText(llm.unload_at, now) : null
      if (until) return until
      if (minutes === 0) return t('chat.llmHint.staysLoaded')
      // held for work (e.g. a chat title) or an older server: no countdown to show
      return minutes ? t('chat.llmHint.unloadsAfter', { n }) : null
    }
    default:
      // without a number: on battery, in short memory or unused after typing it goes earlier
      if (reason === 'leerlauf') return t('chat.llmHint.idleUnloaded')
      if (reason === 'manuell') return t('chat.llmHint.manual')
      if (reason === 'absturz') return t('chat.llmHint.crashed')
      if (reason === 'wechsel') return t('chat.llmHint.switched')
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
    const timer = window.setTimeout(() => setWidth(null), 600)
    return () => window.clearTimeout(timer)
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
 * The chat model: its name, and one click away the others to choose from and what they need.
 * Signature element: the memory handoff. A small meter stands for the memory of this computer;
 * the block that fills it is whichever model holds it, and it changes hands (and width) whenever
 * the workbench does, so "one model at a time" is visible. In the chat it is there only while
 * something is in memory.
 */
export function ModelPill({
  stream,
  compact,
  mode = 'chat',
  asked = 0,
}: {
  stream: StreamState | null
  compact?: boolean
  /** Counts up: something on the page sent the person here to choose another model. */
  asked?: number
  mode?: 'chat' | 'bild'
}) {
  const { connection, status, unloadLlm } = useStudio()
  const toast = useToast()
  const t = useT()
  const [open, setOpen] = useState(false)
  const seen = useRef(asked)
  useEffect(() => {
    if (asked === seen.current) return
    seen.current = asked
    setOpen(true)
  }, [asked])
  const s = derive(connection, status, stream, mode)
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
      toast(t('chat.pill.unloaded'))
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
  // the spoken name begins with the visible text (voice control), then says the rest
  const more = [text !== s.label && s.label, s.state, s.sub].filter(Boolean).join(', ')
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
        aria-label={more ? t('chat.pill.ariaSub', { label: text, sub: more }) : t('chat.pill.aria', { label: text })}
        title={s.state ? t('chat.pill.title', { name: s.label, state: s.state }) : undefined}
        onClick={() => setOpen((o) => !o)}
      >
        {(compact ? s.holder === 'image' || s.holder === 'text-loading' : s.holder !== 'none' || mode === 'bild') && (
          <span className={cx('mem', `mem--${s.holder}`, `mem--${s.tone}`)} aria-hidden>
            <span className="mem__block" />
          </span>
        )}
        <PillLabel text={text} />
        {s.sub && !compact && <span className="pill__sub">· {s.sub}</span>}
        <ChevronDown className="pill__chev" width={14} height={14} aria-hidden />
      </button>
      {/* the chat says its own phases ("Qwen is writing"); here only what the chat does not say */}
      <span className="sr-only" aria-live="polite">
        {s.holder === 'image' || s.tone === 'err' ? s.label : ''}
      </span>
      {mounted && (
        <div
          ref={pop}
          className="pop pill-pop"
          id={popId}
          role="dialog"
          aria-label={t('chat.pill.dialog')}
          tabIndex={-1}
          data-closing={closing || undefined}
        >
          <ChatModels status={status} onLeave={() => setOpen(false)} />
          <MemoryPanel
            mem={mem}
            failed={memFailed}
            status={status}
            hint={hint}
            hintId={hintId}
            note={`${t('chat.pill.note')}${isMacUI(status) ? ` ${t('chat.pill.measured')}` : ''}`}
            unloadButton={
              canShowUnload ? (
                <button
                  type="button"
                  className="btn btn--secondary btn--xs mem-legend__act"
                  aria-disabled={unloadBlocked || undefined}
                  aria-describedby={hint ? hintId : undefined}
                  aria-busy={unloading || undefined}
                  title={llmState === 'ready' ? t('chat.pill.unloadTitle') : undefined}
                  onClick={unload}
                >
                  {unloading && <Spinner size={12} />}
                  {t('chat.pill.unloadNow')}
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
  note,
  unloadButton,
}: {
  mem: MemoryView | null
  failed: boolean
  status: ReturnType<typeof useStudio>['status']
  hint: string | null
  hintId: string
  note: string
  unloadButton: ReactNode
}) {
  const t = useT()
  const [usesOpen, setUsesOpen] = useFolded()
  const llmState = status?.llm.state ?? 'unloaded'
  const chatName = loadedModelName(status)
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
      label: chatName ? t('chat.memory.chatNamed', { name: chatName }) : t('chat.memory.chatModel'),
      bytes: qwenBytes,
      tone: 'text',
      state: status ? (vision ? t('chat.llmState.withVision', { state: llmStateText(llmState) }) : llmStateText(llmState)) : '–',
      holder: qwenLoaded,
    },
    {
      key: 'bild',
      label: t(status?.workbench_clip ? 'chat.memory.clipModel' : 'chat.memory.imageModel'),
      bytes: engineBytes,
      tone: 'image',
      state:
        status?.workbench === 'bild'
          ? engineBytes != null
            ? t('chat.memory.computing')
            : t('chat.memory.loading')
          : t('chat.memory.notLoaded'),
      holder: status?.workbench === 'bild',
    },
    ...(helperThere
      ? [
          {
            key: 'helfer',
            label: t('chat.memory.helper'),
            bytes: helperBytes,
            tone: 'helper',
            state: status?.helper?.state === 'unloaded' || !mem?.helper ? t('chat.memory.notLoaded') : t('chat.memory.loaded'),
            holder: !!mem?.helper,
          },
        ]
      : []),
    ...(mem?.diktat
      ? [
          {
            key: 'diktat',
            label: t('chat.memory.dictation'),
            bytes: diktatBytes,
            tone: 'helper',
            state: status?.diktat?.state === 'busy' ? t('chat.memory.transcribing') : t('chat.memory.loaded'),
            holder: true,
          },
        ]
      : []),
    ...(mem?.leerlauf
      ? [
          {
            // idle-time work: image descriptions and/or the embedding model for your folders
            key: 'leerlauf',
            label: t('chat.memory.idle', { models: formatList(mem.leerlauf.models) }),
            bytes: mem.leerlauf.bytes,
            tone: 'helper',
            state:
              status?.leerlauf?.beschreiben.state === 'arbeitet' || status?.leerlauf?.wissen.state === 'arbeitet'
                ? t('chat.memory.working')
                : t('chat.memory.loaded'),
            holder: true,
          },
        ]
      : []),
    { key: 'andere', label: t('chat.memory.others'), bytes: others, tone: 'others' },
  ]
  const pct = (b: number | null) => (b != null && total ? Math.max(0, Math.min(100, (b / total) * 100)) : 0)
  // the stable server values stay German ids; only their labels are translated
  const pressure = mem?.pressure === 'kritisch' ? 'critical' : mem?.pressure === 'erhoeht' ? 'elevated' : mem?.pressure ? 'normal' : null
  const pressureText =
    pressure === 'critical'
      ? t('chat.memory.pressureCritical')
      : pressure === 'elevated'
        ? t('chat.memory.pressureElevated')
        : t('chat.memory.pressureNormal')
  const swap = mem?.swap_used && mem.swap_used > 64 * 1024 * 1024 ? mem.swap_used : null
  return (
    <section className="pill-pop__memory" aria-label={t('chat.memory.title')}>
      {(hint || unloadButton) && (
        <div className="pill-pop__state">
          {hint && <p className="mem-legend__hint" id={hintId}>{hint}</p>}
          {unloadButton}
        </div>
      )}
      <div className="mem-track__head">
        <p className="pop__title">{t('chat.memory.title')}</p>
        <span className="mem-track__total">{mem && total ? t('chat.memory.barFree', { free: bytes(free), total: bytes(total) }) : failed ? '' : '…'}</span>
      </div>
      <div
        className={cx('mem-bar', !mem && 'is-loading')}
        role="img"
        aria-label={
          mem && total
            ? [
                t('chat.memory.barFree', { free: bytes(free), total: bytes(total) }),
                qwenBytes ? t('chat.memory.barQwen', { size: bytes(qwenBytes) }) : null,
                engineBytes ? t('chat.memory.barImage', { size: bytes(engineBytes) }) : null,
              ]
                .filter(Boolean)
                .join(', ')
            : t('chat.memory.measuring')
        }
      >
        {segments.map((seg) =>
          seg.bytes ? (
            <span key={seg.key} className={`mem-bar__seg mem-bar__seg--${seg.tone}`} style={{ '--w': `${pct(seg.bytes)}%` } as CSSProperties} />
          ) : null,
        )}
      </div>
      {pressure && pressure !== 'normal' && <p className="mem-legend__short">{t('chat.memory.short')}</p>}
      {failed && !mem && <p className="mem-legend__fail">{t('chat.memory.failed')}</p>}
      <details className="mem-uses" open={usesOpen} onToggle={(e) => setUsesOpen(e.currentTarget.open)}>
        <summary>{t('chat.memory.uses')}</summary>
        <dl className="mem-legend">
          {segments.map((seg) => (
            <div key={seg.key} className={cx(seg.holder && 'is-holder')}>
              <dt>
                <span className={`mem-legend__swatch mem-legend__swatch--${seg.tone}`} aria-hidden />
                {seg.label}
                <span className="mem-legend__bytes">{seg.bytes != null ? bytes(seg.bytes) : seg.key === 'andere' && !mem ? '…' : ''}</span>
              </dt>
              {seg.state && <dd>{seg.state}</dd>}
            </div>
          ))}
          <div className="mem-legend__free">
            <dt>
              <span className="mem-legend__swatch mem-legend__swatch--free" aria-hidden />
              {t('chat.memory.free')}
              <span className="mem-legend__bytes">{free != null ? bytes(free) : mem ? '–' : '…'}</span>
            </dt>
            {(pressure || swap) && (
              <dd className={cx(pressure && pressure !== 'normal' && 'is-warn')}>
                {pressure ? t('chat.memory.pressure', { level: pressureText }) : null}
                {pressure && swap ? ' · ' : null}
                {swap ? t('chat.memory.swap', { size: bytes(swap) }) : null}
              </dd>
            )}
          </div>
        </dl>
        <p className="pop__note">{note}</p>
      </details>
    </section>
  )
}

/**
 * The installed chat models, to change with one click, and what stands in the way of an answer:
 * no model, none chosen, a drive that is not there, a running download.
 */
function ChatModels({ status, onLeave }: { status: ReturnType<typeof useStudio>['status']; onLeave: () => void }) {
  const t = useT()
  const toast = useToast()
  const { list, reload } = useModelList(!!status?.models)
  const [switching, setSwitching] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const headId = useId()
  const installed = list?.models.filter((m) => m.role === 'chat' && m.state === 'installed' && !m.retired) ?? []
  const active = list?.active.chat ?? null
  const answering = status?.llm.state === 'generating'
  const choose = async (id: string, name: string) => {
    if (id === active || switching || answering) return
    setSwitching(id)
    setError(null)
    try {
      await modelsApi.setActiveChat(id)
      await reload()
      toast(t('models.done.switched', { name }))
    } catch (err) {
      setError(errorText(err))
    } finally {
      setSwitching(null)
    }
  }
  return (
    <section className="pill-models" aria-labelledby={headId}>
      <p className="pop__title" id={headId}>{t('chat.memory.chatModel')}</p>
      {installed.length > 0 && (
        <ul className="pill-models__list">
          {installed.map((m) => (
            <li key={m.id}>
              <button
                type="button"
                className={cx('pill-models__item', m.id === active && 'is-on')}
                aria-pressed={m.id === active}
                aria-disabled={(answering && m.id !== active) || undefined}
                aria-busy={switching === m.id || undefined}
                onClick={() => void choose(m.id, m.name)}
              >
                <span className="pill-models__name">{m.name}</span>
                {m.vision && <span className="pill-models__sees">{t('chat.pill.sees')}</span>}
                {switching === m.id ? <Spinner size={14} /> : m.id === active && <Check width={16} height={16} strokeWidth={2} aria-hidden />}
              </button>
            </li>
          ))}
        </ul>
      )}
      {installed.length > 1 && answering && <p className="pill-models__wait">{t('chat.pill.switchLater')}</p>}
      {error && <ErrorNote>{error}</ErrorNote>}
      <ModelsHint status={status} onOpen={onLeave} />
    </section>
  )
}

/** A missing chat model or a running download, and the way to the Models page. */
function ModelsHint({ status, onOpen }: { status: ReturnType<typeof useStudio>['status']; onOpen: () => void }) {
  const t = useT()
  const models = status?.models
  // The status only says when a download starts and ends; the events carry its progress
  const [event, setEvent] = useState<ModelEvent | null>(null)
  useEffect(() => {
    const on = (e: Event) => setEvent((e as CustomEvent<ModelEvent>).detail)
    window.addEventListener(MODELS_EVENT, on)
    return () => window.removeEventListener(MODELS_EVENT, on)
  }, [])
  if (!models) return null
  const missing = models.needs_setup && !models.active_chat
  const noDrive = models.drive_missing
  const running = models.downloads.find((d) => d.state === 'running') ?? null
  const onProcessor = cpuReasonText(status.llm)
  const open = () => {
    onOpen()
    openModelsPage('chat')
  }
  return (
    <div className={cx('pill-pop__models', (missing || noDrive || models.choose_chat || onProcessor) && 'is-missing')}>
      {noDrive && <p className="pill-pop__models-text">{t('backup.drive.text', { path: noDrive })}</p>}
      {missing && <p className="pill-pop__models-text">{t('models.pill.missing')}</p>}
      {models.choose_chat && <p className="pill-pop__models-text">{t('models.pill.chooseHint')}</p>}
      {onProcessor && <p className="pill-pop__models-text">{onProcessor}</p>}
      {running && (
        <p className="pill-pop__models-text">{t('models.pill.downloading', { name: running.name, percent: formatPercent(event?.id === running.id ? jobFraction(event.job) : running.progress) })}</p>
      )}
      <button type="button" className="link-btn" onClick={open}>
        {t('models.pill.manage')}
      </button>
    </div>
  )
}
