/** The microphone and the voices of a spoken conversation (talk.ts has the order of things). */
import { micErrorText, pickRecorderType, recordingToWav } from './dictation'
import { playBlob, speechBlob, transcribe } from './audioTools'
import { InterruptGate, SpeechGate } from './talk'
import { speak } from './conversation'

const TICK_MS = 50
/** While nobody speaks the recording starts anew now and then: only speech is worth keeping. */
const FRESH_MS = 8_000

export interface Ear {
  hear(signal: AbortSignal, on?: boolean): Promise<Blob | null>
  interrupted(signal: AbortSignal): Promise<void>
  close(): void
}

/** Asks for the microphone once and keeps it for the whole conversation. */
export async function openEar(onLevel: (level: number) => void): Promise<Ear> {
  const stream = await navigator.mediaDevices
    .getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
    .catch((err) => { throw Error(micErrorText(err), { cause: err }) })
  const context = new AudioContext()
  const analyser = context.createAnalyser()
  analyser.fftSize = 1024
  context.createMediaStreamSource(stream).connect(analyser)
  const samples = new Float32Array(analyser.fftSize)

  interface Take { recorder: MediaRecorder; chunks: Blob[]; from: number }
  const record = (): Take => {
    const type = pickRecorderType()
    const recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined)
    const chunks: Blob[] = []
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data) }
    recorder.start()
    return { recorder, chunks, from: performance.now() }
  }
  const drop = (take: Take | null) => { if (take?.recorder.state === 'recording') take.recorder.stop() }
  const finish = (take: Take) => new Promise<Blob>((ok) => {
    const done = () => ok(new Blob(take.chunks, { type: take.recorder.mimeType || take.chunks[0]?.type || 'audio/webm' }))
    if (take.recorder.state !== 'recording') return done()
    take.recorder.onstop = done
    take.recorder.stop()
  })
  /** Measures until `each` says it is over; the signal ends it with an error. */
  const watch = (signal: AbortSignal, each: (level: number, ms: number) => boolean) =>
    new Promise<void>((ok, no) => {
      const from = performance.now()
      const end = () => { window.clearInterval(timer); signal.removeEventListener('abort', off) }
      const off = () => { end(); no(signal.reason) }
      const timer = window.setInterval(() => {
        // the cable was pulled, or another app took the microphone
        if (stream.getAudioTracks().some((track) => track.readyState === 'ended')) {
          end()
          return no(Error(micErrorText(new DOMException('', 'NotReadableError'))))
        }
        analyser.getFloatTimeDomainData(samples)
        let sum = 0
        for (const s of samples) sum += s * s
        const level = Math.sqrt(sum / samples.length)
        onLevel(level)
        if (each(level, performance.now() - from)) { end(); ok() }
      }, TICK_MS)
      if (signal.aborted) off()
      else signal.addEventListener('abort', off, { once: true })
    })

  /** Runs since the first loud moment of an interruption, so that its first word is not lost. */
  let started: Take | null = null
  return {
    async hear(signal, on = false) {
      let take = (on && started) || record()
      const gate = new SpeechGate(on && started ? 0 : undefined)
      started = null
      let silent = false
      try {
        await watch(signal, (level, ms) => {
          const state = gate.hear(level, ms)
          if (state === 'wait' && performance.now() - take.from > FRESH_MS && level < 0.012) {
            drop(take)
            take = record()
          }
          silent = state === 'silence'
          // noise before the first word is in the recording too, and the server takes two minutes
          return silent || state === 'done' || (state === 'speaking' && performance.now() - take.from > 115_000)
        })
        return silent ? null : await finish(take)
      } finally {
        drop(take)
        onLevel(0)
      }
    },
    async interrupted(signal) {
      const gate = new InterruptGate()
      try {
        await watch(signal, (level, ms) => {
          const state = gate.hear(level, ms)
          if (state === 'no') { drop(started); started = null }
          else started ??= record()
          return state === 'yes'
        })
      } catch (err) {
        drop(started)
        started = null
        throw err
      }
    },
    close() {
      drop(started)
      stream.getTracks().forEach((track) => track.stop())
      void context.close().catch(() => {})
    },
  }
}

/** What was said, written by Whisper on this computer. `cpu`: id of the model for the processor, '' = the dictation model. */
export async function writeDown(sound: Blob, cpu: string, signal: AbortSignal): Promise<string> {
  const { wav, seconds } = await recordingToWav(sound)
  if (seconds < 0.35) return ''
  return (await transcribe(wav, cpu, signal)).text ?? ''
}

/** Gets a piece ready to be heard: an installed voice computes it now, the voice of the computer needs nothing. */
export async function prepareVoice(text: string, voice: SpeechSynthesisVoice | string, speed: number, signal: AbortSignal) {
  if (typeof voice !== 'string') return (s: AbortSignal) => speak(text, voice, s, speed)
  const blob = await speechBlob(text, voice, speed, signal)
  return (s: AbortSignal) => playBlob(blob, s)
}
