import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Mic, MicOff, Square } from 'lucide-react'
import { api } from '../api/client'
import { errorText, useStudio } from '../state/studio'
import {
  DIKTAT_MAX_SECONDS,
  canDictate,
  insertDictation,
  micErrorText,
  pickRecorderType,
  recordClock,
  recordingToWav,
} from '../lib/dictation'
import { dictationMode, featureReason } from '../lib/platform'
import { getLang, t as translate, useT } from '../i18n'
import { Spinner, cx, useToast } from './ui'

/** Nobody can see or stop this recording: another page or area is open, or a window lies over it. */
function outOfSight(chip: HTMLElement | null) {
  if (!chip || chip.closest('[hidden], dialog:not([open])')) return true
  return [...chip.ownerDocument.querySelectorAll('dialog[open]')].some((d) => !d.contains(chip))
}

type Phase = 'idle' | 'starting' | 'recording' | 'working'

interface Props {
  /** The field the text goes into (at the caret, or replacing the selection). */
  inputRef: React.RefObject<HTMLTextAreaElement | null>
  /**
   * Changes the text of the field (the parent owns the state). The setter from the start of the
   * recording counts: the text goes where it was spoken, also when the field shows another chat by now.
   */
  onInsert: (change: (now: string) => string) => void
  /** Whisper's language; default: the UI language. "auto" lets Whisper detect it. */
  sprache?: 'de' | 'en' | 'auto'
  disabled?: boolean
  /** Where it sits, for the accessible name ("Dictate message"). Default: "Dictate". */
  label?: string
}

/**
 * Mic chip for a composer: click to record (the computer's microphone), click again to stop; local
 * Whisper writes the text in, at the caret. Esc while recording discards the recording.
 * Hidden when Whisper is not installed or the browser cannot record. Where this version has no
 * dictation, or the Enterprise policy no model for it, a dimmed chip says why instead of a dead button.
 */
export function DictateChip({ inputRef, onInsert, sprache, disabled, label }: Props) {
  const { status, connection } = useStudio()
  const toast = useToast()
  const t = useT()
  const [phase, setPhase] = useState<Phase>('idle')
  const [elapsed, setElapsed] = useState(0)
  const [announce, setAnnounce] = useState('')
  const descId = useId()
  const rec = useRef<{
    recorder: MediaRecorder
    stream: MediaStream
    chunks: Blob[]
    started: number
    timer: number
    raf: number
    audio: AudioContext | null
    discard: boolean
  } | null>(null)
  const ctrl = useRef<AbortController | null>(null)
  // A recording Whisper could not take now (too little memory). Only here, never on the disk.
  const [kept, setKept] = useState<{ blob: Blob; insert: Props['onInsert'] }>()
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
      if (rec.current) rec.current.discard = true
      if (rec.current?.recorder.state === 'recording') rec.current.recorder.stop()
      release()
      ctrl.current?.abort()
    }
  }, [release])

  const transcribe = useCallback(
    async (blob: Blob, insert: Props['onInsert']) => {
      setPhase('working')
      setKept(undefined)
      setAnnounce(translate('chat.dictation.working'))
      const ac = new AbortController()
      ctrl.current = ac
      try {
        const { wav } = await recordingToWav(blob)
        const result = await api.dictate(wav, sprache ?? getLang(), ac.signal)
        if (result.leer || !result.text.trim()) {
          toast(translate('chat.dictation.nothing'))
          setAnnounce(translate('chat.dictation.nothingShort'))
          return
        }
        let caret: number | undefined
        insert((now) => {
          const el = inputRef.current
          // another text in the field: to the end of the own one
          const here = el?.value === now
          const next = insertDictation(now, here ? el.selectionStart : now.length, here ? el.selectionEnd : now.length, result.text)
          if (here) caret = next.caret
          return next.value
        })
        setAnnounce(translate('chat.dictation.inserted'))
        requestAnimationFrame(() => {
          const field = inputRef.current
          if (!field || caret === undefined) return
          field.focus()
          field.setSelectionRange(caret, caret)
        })
      } catch (err) {
        if (ac.signal.aborted) return
        const name = err instanceof DOMException ? err.name : ''
        if (name !== 'EncodingError') setKept({ blob, insert })
        toast(name === 'EncodingError' ? micErrorText(err) : translate('chat.dictation.failed', { error: errorText(err) }), 'error')
        setAnnounce(name === 'EncodingError' ? '' : translate('creative.dictation.kept'))
      } finally {
        if (ctrl.current === ac) ctrl.current = null
        setPhase('idle')
      }
    },
    [inputRef, sprache, toast],
  )

  const stop = useCallback((discard = false) => {
    const r = rec.current
    if (!r) return
    r.discard = discard
    if (r.recorder.state === 'recording') r.recorder.stop()
  }, [])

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
    if (outOfSight(chip.current)) {
      stream.getTracks().forEach((t) => t.stop())
      setPhase('idle')
      return
    }
    let recorder: MediaRecorder
    try {
      const type = pickRecorderType()
      recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined)
    } catch (err) {
      stream.getTracks().forEach((t) => t.stop())
      setPhase('idle')
      toast(micErrorText(err), 'error')
      return
    }
    const chunks: Blob[] = []
    const started = performance.now()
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
    const state = {
      recorder,
      stream,
      chunks,
      started,
      timer: 0,
      raf: 0,
      audio,
      discard: false,
    }
    const meter = () => {
      if (!analyser || rec.current !== state) return
      analyser.getFloatTimeDomainData(samples)
      let sum = 0
      for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i]
      const rms = Math.sqrt(sum / samples.length)
      dotRef.current?.style.setProperty('--lvl', Math.min(1, rms * 6).toFixed(2))
      state.raf = requestAnimationFrame(meter)
    }
    recorder.ondataavailable = (e) => {
      if (e.data.size) chunks.push(e.data)
    }
    recorder.onstop = () => {
      const discard = state.discard
      const type = recorder.mimeType || chunks[0]?.type || 'audio/webm'
      release()
      if (discard || !chunks.length) {
        setPhase('idle')
        setAnnounce(discard ? translate('chat.dictation.discarded') : '')
        return
      }
      void transcribe(new Blob(chunks, { type }), onInsert)
    }
    let shown = -1
    state.timer = window.setInterval(() => {
      const secs = (performance.now() - started) / 1000
      // the clock shows whole seconds: re-render only when it changes
      if (Math.floor(secs) !== shown) {
        shown = Math.floor(secs)
        setElapsed(secs)
      }
      // left without a click on stop: what was said is written, the microphone closes
      if ((secs >= DIKTAT_MAX_SECONDS || outOfSight(chip.current)) && recorder.state === 'recording') recorder.stop()
    }, 250)
    rec.current = state
    recorder.start()
    state.raf = requestAnimationFrame(meter)
    setElapsed(0)
    setPhase('recording')
    setAnnounce(translate('chat.dictation.recording'))
  }, [phase, onInsert, release, toast, transcribe])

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

  // 20 seconds before the end: said once, the countdown in the title shows only on hover
  const nearEnd = phase === 'recording' && DIKTAT_MAX_SECONDS - elapsed < 20
  useEffect(() => {
    if (nearEnd) setAnnounce(translate('chat.dictation.nearEnd'))
  }, [nearEnd])

  if (mode === 'platform' || mode === 'notApproved')
    return <DictationUnavailable
      label={t(mode === 'platform' ? 'platform.dictation.chipLabel' : 'platform.dictation.chipNotApproved')}
      reason={featureReason(status?.features, 'dictation') ?? t('platform.reason.generic')} />
  if (!available) return null

  const recording = phase === 'recording'
  const working = phase === 'working' || phase === 'starting'
  const left = Math.max(0, DIKTAT_MAX_SECONDS - elapsed)
  return (
    <>
      <button
        ref={chip}
        type="button"
        className={cx('chip dictate', recording ? 'is-recording' : 'chip--icon', working && 'is-working')}
        // an action button, not a toggle: the name says what a click does and stays put while
        // the clock ticks; time and Esc sit in the description (no live region)
        aria-label={recording ? t('chat.dictation.stopInsert') : working ? t('chat.dictation.transcribing') : (label ?? t('chat.dictation.label'))}
        aria-describedby={recording ? descId : undefined}
        aria-busy={working || undefined}
        title={
          recording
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
              {recordClock(elapsed)} / {recordClock(DIKTAT_MAX_SECONDS)}
            </span>
            <Square width={10} height={10} fill="currentColor" aria-hidden />
          </>
        ) : working ? (
          <Spinner size={14} />
        ) : (
          <Mic width={15} height={15} strokeWidth={1.75} aria-hidden />
        )}
      </button>
      {kept && phase === 'idle' && (
        <>
          <button type="button" className="chip" disabled={disabled || offline} aria-label={t('creative.dictation.retry')} onClick={() => void transcribe(kept.blob, kept.insert)}>
            {t('creative.dictation.retryShort')}
          </button>
          <button type="button" className="chip" aria-label={t('creative.dictation.discard')} onClick={() => { setKept(undefined); setAnnounce(translate('chat.dictation.discarded')) }}>
            {t('creative.dictation.discardShort')}
          </button>
        </>
      )}
      {recording && (
        <span id={descId} className="sr-only">
          {t('chat.dictation.running', { elapsed: recordClock(elapsed), max: recordClock(DIKTAT_MAX_SECONDS) })}
        </span>
      )}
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
