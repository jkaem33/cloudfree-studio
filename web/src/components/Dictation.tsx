import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Mic, MicOff, Square } from 'lucide-react'
import { api } from '../api/client'
import { errorText, useStudio } from '../state/studio'
import { canDictate, insertDictation, micErrorText, recordClock, recordingToWavs } from '../lib/dictation'
import { LONG_SECONDS, PartRecorder, type Part } from '../lib/longRecording'
import { dictationMode, featureReason } from '../lib/platform'
import { ariaKeys, pressed, type ShortcutId } from '../lib/shortcuts'
import { openModelsPage } from '../state/models'
import { getLang, t as translate, useT } from '../i18n'
import { Spinner, cx, useToast } from './ui'
import { SendAfterChip } from './VoiceChips'

/** Nobody can see or stop this recording: another page or area is open, or a window lies over it. */
function outOfSight(chip: HTMLElement | null) {
  if (!chip || chip.closest('[hidden], dialog:not([open])')) return true
  return [...chip.ownerDocument.querySelectorAll('dialog[open]')].some((d) => !d.contains(chip))
}

type Phase = 'idle' | 'starting' | 'recording' | 'working'

/** One dictation with its parts: written one after another, some already while the person still speaks. */
interface Spoken {
  parts: (Part & { text?: string })[]
  insert: Props['onInsert']
  done?: Props['onDone']
  /** The recording has ended: what is written goes into the field. */
  over: boolean
  busy: boolean
  /** Seconds of work for one second of speech, from the last part. */
  pace?: number
  failed?: unknown
  /** The browser could not read a part of the recording. */
  unreadable?: unknown
  ctrl: AbortController
}
interface Progress { part: number; of: number; left: number | null }

/** Which part is being written, and how long the rest takes at the pace so far. null: only one part. */
function progressOf({ parts, pace }: Spoken): Progress | null {
  const i = parts.findIndex((p) => p.text === undefined)
  if (i < 0 || parts.length < 2) return null
  const seconds = parts.slice(i).reduce((sum, p) => sum + p.seconds, 0)
  return { part: i + 1, of: parts.length, left: pace ? pace * seconds : null }
}

interface Props {
  /** The field the text goes into (at the caret, or replacing the selection). */
  inputRef: React.RefObject<HTMLTextAreaElement | null>
  /**
   * Changes the text of the field (the parent owns the state). The setter from the start of the
   * recording counts: the text goes where it was spoken, also when the field shows another chat by now.
   */
  onInsert: (change: (now: string) => string) => void
  /** The whole dictation is in the text now (the function from the start of the recording, like `onInsert`). */
  onDone?: (text: string) => void
  /** Whisper's language; default: the UI language. "auto" lets Whisper detect it. */
  sprache?: 'de' | 'en' | 'auto'
  disabled?: boolean
  /** A shortcut that presses this chip, for the one field it stands for. */
  keys?: ShortcutId
  /** Where it sits, for the accessible name ("Dictate message"). Default: "Dictate". */
  label?: string
}

/**
 * Mic chip for a composer: click to record (the computer's microphone, up to ten minutes), click again
 * to stop; local Whisper writes the text in, at the caret. Esc while recording discards the recording.
 * A long recording is written in parts (lib/longRecording.ts), some of them while the person still
 * speaks. When one fails, the text before it goes into the field and the rest waits for another try.
 * Without its model the click says so and leads to the Models page. Hidden when the browser cannot
 * record. Where this version has no dictation, or the Enterprise policy no model for it, a dimmed chip
 * says why instead of a dead button.
 */
export function DictateChip({ inputRef, onInsert, onDone, sprache, disabled, keys, label }: Props) {
  const { status, connection } = useStudio()
  const toast = useToast()
  const t = useT()
  const [phase, setPhase] = useState<Phase>('idle')
  const [elapsed, setElapsed] = useState(0)
  const [announce, setAnnounce] = useState('')
  const descId = useId()
  const rec = useRef<{
    recorder: PartRecorder
    stream: MediaStream
    timer: number
    raf: number
    audio: AudioContext | null
  } | null>(null)
  const spoken = useRef<Spoken | null>(null)
  const [progress, setProgress] = useState<Progress | null>(null)
  // What Whisper could not take now (too little memory). Only here, never on the disk.
  const [kept, setKept] = useState<{ parts: Part[]; insert: Props['onInsert'] }>()
  // the level dot is written directly (60 times a second), not through React state
  const dotRef = useRef<HTMLSpanElement | null>(null)
  const chip = useRef<HTMLButtonElement>(null)
  // false after unmount: a pending microphone prompt must not start a recording then
  const mounted = useRef(true)
  const mode = dictationMode(status, canDictate())
  const available = mode === 'ready'
  const offline = connection === 'offline'

  const release = useCallback(() => {
    const r = rec.current
    if (!r) return
    window.clearInterval(r.timer)
    cancelAnimationFrame(r.raf)
    r.stream.getTracks().forEach((t) => t.stop())
    void r.audio?.close().catch(() => {})
    rec.current = null
  }, [])

  // leaving the page or unmounting: never keep the microphone open
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      spoken.current?.ctrl.abort()
      rec.current?.recorder.stop(true)
      release()
    }
  }, [release])

  /** The recording is over and written as far as possible: into the field with it. */
  const finish = useCallback(
    (s: Spoken) => {
      if (spoken.current === s) spoken.current = null
      const open = s.parts.findIndex((p) => p.text === undefined)
      const rest = open < 0 ? [] : s.parts.slice(open)
      const understood = s.parts.slice(0, open < 0 ? undefined : open).map((p) => p.text).filter(Boolean).join(' ')
      if (understood) {
        let caret: number | undefined
        s.insert((now) => {
          const el = inputRef.current
          // another text in the field: to the end of the own one
          const here = el?.value === now
          const next = insertDictation(now, here ? el.selectionStart : now.length, here ? el.selectionEnd : now.length, understood)
          if (here) caret = next.caret
          return next.value
        })
        requestAnimationFrame(() => {
          const field = inputRef.current
          if (!field || caret === undefined) return
          field.focus()
          field.setSelectionRange(caret, caret)
        })
      }
      if (rest.length) {
        setKept({ parts: rest, insert: s.insert })
        toast(translate(understood ? 'appMore.dictate.partly' : 'chat.dictation.failed', { error: errorText(s.failed) }), 'error')
        setAnnounce(translate('creative.dictation.kept'))
      } else if (s.unreadable !== undefined) {
        toast(micErrorText(s.unreadable), 'error')
        setAnnounce(understood ? translate('chat.dictation.inserted') : '')
      } else if (!understood) {
        toast(translate('chat.dictation.nothing'))
        setAnnounce(translate('chat.dictation.nothingShort'))
      } else {
        setAnnounce(translate('chat.dictation.inserted'))
        s.done?.(understood)
      }
      setProgress(null)
      setPhase('idle')
    },
    [inputRef, toast],
  )

  /** Whisper writes the parts in order, one at a time; what failed is tried again with the next part. */
  const write = useCallback(
    async (s: Spoken) => {
      if (s.busy) return
      s.busy = true
      s.failed = undefined
      for (let i: number; s.failed === undefined && (i = s.parts.findIndex((p) => p.text === undefined)) >= 0; ) {
        const part = s.parts[i]
        if (s.over) setProgress(progressOf(s))
        try {
          const texts: string[] = []
          for (const wav of await recordingToWavs(part.blob, LONG_SECONDS)) {
            const result = await api.dictate(wav, sprache ?? getLang(), s.ctrl.signal)
            if (result.dauer && result.sekunden) s.pace = result.dauer / result.sekunden
            if (!result.leer) texts.push(result.text.trim())
          }
          part.text = texts.join(' ')
        } catch (err) {
          if (s.ctrl.signal.aborted) return
          if (err instanceof DOMException && err.name === 'EncodingError') {
            s.unreadable = err
            part.text = ''
          } else if (s.parts.length > 1 && part.seconds < 1) {
            part.text = '' // stopped right after a new part began: too short to hold a word
          } else s.failed = err ?? true
        }
      }
      s.busy = false
      // the prompt helper is writing into the field: it would write over these words
      while (s.over && inputRef.current?.readOnly && !s.ctrl.signal.aborted) await new Promise((ok) => setTimeout(ok, 100))
      if (s.over && !s.ctrl.signal.aborted) finish(s)
    },
    [finish, inputRef, sprache],
  )

  const transcribe = useCallback(
    (s: Spoken) => {
      spoken.current = s
      s.over = true
      setPhase('working')
      setKept(undefined)
      setProgress(progressOf(s))
      setAnnounce(translate('chat.dictation.working'))
      void write(s)
    },
    [write],
  )

  const stop = useCallback((discard = false) => rec.current?.recorder.stop(discard), [])

  const start = useCallback(async () => {
    if (phase !== 'idle') return
    setPhase('starting')
    setKept(undefined)
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      })
    } catch (err) {
      if (!mounted.current) return
      setPhase('idle')
      toast(micErrorText(err), 'error')
      return
    }
    if (!mounted.current) {
      // the composer went away while the permission prompt was open: close the microphone again
      stream.getTracks().forEach((t) => t.stop())
      return
    }
    if (outOfSight(chip.current) || inputRef.current?.disabled) {
      stream.getTracks().forEach((t) => t.stop())
      setPhase('idle')
      return
    }
    const said: Spoken = { parts: [], insert: onInsert, done: onDone, over: false, busy: false, ctrl: new AbortController() }
    const started = performance.now()
    let recorder: PartRecorder
    try {
      recorder = new PartRecorder(
        stream,
        (part) => {
          said.parts.push(part)
          // still speaking: this part can be written already. The last one is written below.
          if (recorder.recording) void write(said)
        },
        (discarded) => {
          release()
          if (discarded || !said.parts.length) {
            said.ctrl.abort()
            spoken.current = null
            setPhase('idle')
            setAnnounce(discarded ? translate('chat.dictation.discarded') : '')
            return
          }
          transcribe(said)
        },
      )
    } catch (err) {
      stream.getTracks().forEach((t) => t.stop())
      setPhase('idle')
      toast(micErrorText(err), 'error')
      return
    }
    spoken.current = said
    // a small input meter: you see that the Mac hears you (data, not decoration)
    let audio: AudioContext | null = null
    let analyser: AnalyserNode | null = null
    try {
      const ctx = new AudioContext()
      audio = ctx
      const node = ctx.createAnalyser()
      node.fftSize = 512
      ctx.createMediaStreamSource(stream).connect(node)
      analyser = node
    } catch {
      analyser = null
    }
    const samples = new Float32Array(512)
    const state = { recorder, stream, timer: 0, raf: 0, audio }
    /** null: this browser cannot measure, or the page is in the background */
    let level: number | null = null
    let measured = 0
    const meter = () => {
      if (!analyser || rec.current !== state) return
      analyser.getFloatTimeDomainData(samples)
      let sum = 0
      for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i]
      const rms = Math.sqrt(sum / samples.length)
      level = rms
      measured = performance.now()
      dotRef.current?.style.setProperty('--lvl', Math.min(1, rms * 6).toFixed(2))
      state.raf = requestAnimationFrame(meter)
    }
    let shown = -1
    state.timer = window.setInterval(() => {
      const secs = (performance.now() - started) / 1000
      // the clock shows whole seconds: re-render only when it changes
      if (Math.floor(secs) !== shown) {
        shown = Math.floor(secs)
        setElapsed(secs)
      }
      // left without a click on stop, or a tool began to work with the text: what was said is written, the microphone closes
      if (secs >= LONG_SECONDS || outOfSight(chip.current) || inputRef.current?.disabled) recorder.stop()
      else recorder.tick(performance.now() - measured < 500 ? level : null)
    }, 125)
    rec.current = state
    state.raf = requestAnimationFrame(meter)
    setElapsed(0)
    setPhase('recording')
    setAnnounce(translate('chat.dictation.recording'))
  }, [phase, inputRef, onInsert, onDone, release, toast, transcribe, write])

  // Esc while recording: discard (anywhere on the page, the focus may be in the field)
  useEffect(() => {
    if (phase !== 'recording') return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault()
      e.stopPropagation()
      stop(true)
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [phase, stop])

  useEffect(() => {
    if (!keys) return
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || !pressed(e, keys) || outOfSight(chip.current)) return
      e.preventDefault()
      chip.current?.click()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [keys])

  // 20 seconds before the end: said once, the countdown in the title shows only on hover
  const nearEnd = phase === 'recording' && LONG_SECONDS - elapsed < 20
  useEffect(() => {
    if (nearEnd) setAnnounce(translate('chat.dictation.nearEnd'))
  }, [nearEnd])

  // a slow computer: say once that it goes on, instead of a spinner without a word
  useEffect(() => {
    if (phase !== 'working') return
    const timer = window.setTimeout(() => toast(translate('appMore.dictate.slow')), 8000)
    return () => window.clearTimeout(timer)
  }, [phase, toast])

  if (mode === 'platform' || mode === 'notApproved')
    return <DictationUnavailable
      label={t(mode === 'platform' ? 'platform.dictation.chipLabel' : 'platform.dictation.chipNotApproved')}
      reason={featureReason(status?.features, 'dictation') ?? t('platform.reason.generic')} />
  if (mode === 'missing') {
    const need = t('chat.dictation.needsModel')
    return <button ref={chip} type="button" className="chip dictate chip--icon" aria-label={label ?? t('chat.dictation.label')} title={need}
      aria-description={need} aria-keyshortcuts={keys && ariaKeys(keys)} onClick={() => toast(need, 'neutral', { label: t('appMore.talk.getModel'), onClick: () => openModelsPage('voice') })}>
      <Mic width={15} height={15} strokeWidth={1.75} aria-hidden />
    </button>
  }
  if (!available) return null

  const recording = phase === 'recording'
  const working = phase === 'working' || phase === 'starting'
  const left = Math.max(0, LONG_SECONDS - elapsed)
  const secondsLeft = progress?.left ? Math.max(5, Math.ceil(progress.left / 5) * 5) : 0
  const progressText = !progress ? '' : secondsLeft > 5
    ? t('appMore.dictate.partLeft', { part: progress.part, of: progress.of, time: recordClock(secondsLeft) })
    : t('appMore.dictate.part', { part: progress.part, of: progress.of })
  return (
    <>
      <button
        ref={chip}
        type="button"
        className={cx('chip dictate', recording ? 'is-recording' : !progress && 'chip--icon', working && 'is-working')}
        // an action button, not a toggle: the name says what a click does and stays put while
        // the clock ticks; time and Esc sit in the description (no live region)
        aria-label={recording ? t('chat.dictation.stopInsert') : working ? t('chat.dictation.transcribing') : (label ?? t('chat.dictation.label'))}
        aria-describedby={recording || progress ? descId : undefined}
        aria-busy={working || undefined}
        aria-keyshortcuts={keys && ariaKeys(keys)}
        title={
          progress ? progressText : recording
            ? left < 20
              ? t('chat.dictation.titleRecordingEnds', { n: Math.ceil(left) })
              : t('chat.dictation.titleRecording')
            : t('chat.dictation.titleIdle')
        }
        // while Whisper writes the chip keeps focus (aria-disabled), so the keyboard user stays put
        disabled={(disabled || offline) && !recording && !working}
        aria-disabled={working || undefined}
        onClick={() => {
          if (working) return
          if (recording) stop(false)
          else void start()
        }}
      >
        {recording ? (
          <>
            <span ref={dotRef} className="dictate__dot" aria-hidden style={{ '--lvl': '0' } as React.CSSProperties} />
            <span className="dictate__time">
              {recordClock(elapsed)} / {recordClock(LONG_SECONDS)}
            </span>
            <Square width={10} height={10} fill="currentColor" aria-hidden />
          </>
        ) : working ? (
          <>
            <Spinner size={14} />
            {progress && <span className="dictate__time" aria-hidden>{progress.part} / {progress.of}</span>}
          </>
        ) : (
          <Mic width={15} height={15} strokeWidth={1.75} aria-hidden />
        )}
      </button>
      {recording && onDone && <SendAfterChip />}
      {kept && phase === 'idle' && (
        <>
          <button type="button" className="chip" disabled={disabled || offline} aria-label={t('creative.dictation.retry')} onClick={() => transcribe({ parts: kept.parts.map(({ blob, seconds }) => ({ blob, seconds })), insert: kept.insert, over: true, busy: false, ctrl: new AbortController() })}>
            {t('creative.dictation.retryShort')}
          </button>
          <button type="button" className="chip" aria-label={t('creative.dictation.discard')} onClick={() => { setKept(undefined); setAnnounce(translate('chat.dictation.discarded')) }}>
            {t('creative.dictation.discardShort')}
          </button>
        </>
      )}
      {recording && (
        <span id={descId} className="sr-only">
          {t('chat.dictation.running', { elapsed: recordClock(elapsed), max: recordClock(LONG_SECONDS) })}
        </span>
      )}
      {progress && !recording && <span id={descId} className="sr-only">{progressText}</span>}
      <span className="sr-only" role="status">
        {announce}
      </span>
    </>
  )
}

/**
 * The microphone where dictation does not exist in this version or its model is not approved
 * (Enterprise): focusable and
 * aria-disabled, so its reason is reachable by keyboard and screen reader; a click says it again.
 */
function DictationUnavailable({ label, reason }: { label: string; reason: string }) {
  const toast = useToast()
  const descId = useId()
  return (
    <>
      <button
        type="button"
        className="chip chip--icon is-unavailable"
        aria-label={label}
        aria-describedby={descId}
        aria-disabled="true"
        title={reason}
        onClick={() => toast(reason)}
      >
        <MicOff width={15} height={15} strokeWidth={1.75} aria-hidden />
      </button>
      <span id={descId} className="sr-only">
        {reason}
      </span>
    </>
  )
}
