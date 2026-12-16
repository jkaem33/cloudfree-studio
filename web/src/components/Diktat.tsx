import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Mic, Square } from 'lucide-react'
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
} from '../lib/diktat'
import { Spinner, cx, useToast } from './ui'

type Phase = 'idle' | 'starting' | 'recording' | 'working'

interface Props {
  /** The field the text goes into (at the caret, or replacing the selection). */
  inputRef: React.RefObject<HTMLTextAreaElement | null>
  /** The field's new value (the parent owns the state). */
  onInsert: (value: string) => void
  /** "de" for chat and ideas; "auto" lets Whisper detect the language. */
  sprache?: 'de' | 'en' | 'auto'
  disabled?: boolean
  /** Where it sits, for the accessible name ("Nachricht diktieren"). */
  label?: string
}

/**
 * Mic chip for a composer: click to record (the Mac's microphone), click again to stop; local
 * Whisper writes the text in, at the caret. Esc while recording discards the recording.
 * Hidden when Whisper is not installed or the browser cannot record.
 */
export function DictateChip({ inputRef, onInsert, sprache = 'de', disabled, label = 'Diktieren' }: Props) {
  const { status, connection } = useStudio()
  const toast = useToast()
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
  // the level dot is written directly (60 times a second), not through React state
  const dotRef = useRef<HTMLSpanElement | null>(null)
  // false after unmount: a pending microphone prompt must not start a recording then
  const mounted = useRef(true)
  const available = !!status?.diktat?.available && canDictate()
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
    async (blob: Blob) => {
      setPhase('working')
      setAnnounce('Whisper schreibt ab …')
      const ac = new AbortController()
      ctrl.current = ac
      try {
        const { wav } = await recordingToWav(blob)
        const result = await api.dictate(wav, sprache, ac.signal)
        if (result.leer || !result.text.trim()) {
          toast('Nichts verstanden. Sprich etwas näher am Mac und versuch es noch einmal.')
          setAnnounce('Nichts verstanden.')
          return
        }
        const el = inputRef.current
        const value = el?.value ?? ''
        const start = el ? el.selectionStart : value.length
        const end = el ? el.selectionEnd : value.length
        const next = insertDictation(value, start, end, result.text)
        onInsert(next.value)
        setAnnounce('Diktat eingefügt.')
        requestAnimationFrame(() => {
          const field = inputRef.current
          if (!field) return
          field.focus()
          field.setSelectionRange(next.caret, next.caret)
        })
      } catch (err) {
        if (ac.signal.aborted) return
        const name = err instanceof DOMException ? err.name : ''
        toast(name === 'EncodingError' ? micErrorText(err) : `Diktat: ${errorText(err)}`, 'error')
        setAnnounce('')
      } finally {
        if (ctrl.current === ac) ctrl.current = null
        setPhase('idle')
      }
    },
    [inputRef, onInsert, sprache, toast],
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
        setAnnounce(discard ? 'Diktat verworfen.' : '')
        return
      }
      void transcribe(new Blob(chunks, { type }))
    }
    let shown = -1
    state.timer = window.setInterval(() => {
      const secs = (performance.now() - started) / 1000
      // the clock shows whole seconds: re-render only when it changes
      if (Math.floor(secs) !== shown) {
        shown = Math.floor(secs)
        setElapsed(secs)
      }
      if (secs >= DIKTAT_MAX_SECONDS && recorder.state === 'recording') recorder.stop()
    }, 250)
    rec.current = state
    recorder.start()
    state.raf = requestAnimationFrame(meter)
    setElapsed(0)
    setPhase('recording')
    setAnnounce('Aufnahme läuft. Noch einmal drücken zum Einfügen, Escape verwirft. Höchstens 2 Minuten.')
  }, [phase, release, toast, transcribe])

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
    if (nearEnd) setAnnounce('Noch 20 Sekunden, dann fügt Cloudfree Studio das Diktat ein.')
  }, [nearEnd])

  if (!available) return null

  const recording = phase === 'recording'
  const working = phase === 'working' || phase === 'starting'
  const left = Math.max(0, DIKTAT_MAX_SECONDS - elapsed)
  return (
    <>
      <button
        type="button"
        className={cx('chip dictate', recording ? 'is-recording' : 'chip--icon', working && 'is-working')}
        // an action button, not a toggle: the name says what a click does and stays put while
        // the clock ticks; time and Esc sit in the description (no live region)
        aria-label={recording ? 'Diktat beenden und einfügen' : working ? 'Diktat wird abgeschrieben' : label}
        aria-describedby={recording ? descId : undefined}
        aria-busy={working || undefined}
        title={
          recording
            ? `Noch einmal klicken: einfügen. Esc: verwerfen.${left < 20 ? ` Endet in ${Math.ceil(left)} s.` : ''}`
            : 'Diktieren: Whisper schreibt lokal auf diesem Mac mit (höchstens 2 Minuten)'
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
      {recording && (
        <span id={descId} className="sr-only">
          Läuft seit {recordClock(elapsed)} von höchstens {recordClock(DIKTAT_MAX_SECONDS)}. Esc verwirft.
        </span>
      )}
      <span className="sr-only" role="status">
        {announce}
      </span>
    </>
  )
}
