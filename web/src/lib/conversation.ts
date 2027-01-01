import { micErrorText, pickRecorderType, recordingToWav } from './dictation'
import { playSpeech, transcribe } from './audioTools'
import { runStep } from './step'
import { speechText } from './talk'
import { t } from '../i18n'

export class VoiceGate {
  private start = 0
  private last = 0
  private voiced = 0

  update(rms: number, ms: number) {
    if (rms > 0.015) {
      this.voiced++
      this.last = ms
      if (this.voiced === 3) this.start = ms
    }
    if (this.voiced >= 3 && (ms - this.last > 950 || ms - this.start > 55000)) return 'done'
    if (this.voiced < 3 && ms > 15000) return 'timeout'
    return 'listen'
  }
}

async function listen(signal: AbortSignal) {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
    .catch(err => { throw Error(micErrorText(err)) })
  let context: AudioContext | undefined
  try {
    signal.throwIfAborted()
    context = new AudioContext()
    const analyser = context.createAnalyser()
    context.createMediaStreamSource(stream).connect(analyser)
    const samples = new Float32Array(analyser.fftSize)
    const recorder = new MediaRecorder(stream, { mimeType: pickRecorderType() ?? '' })
    const gate = new VoiceGate()
    const parts: Blob[] = []
    const audio = await new Promise<Blob | null>((resolve, reject) => {
      const start = performance.now()
      let timeout = false
      const stop = () => { if (recorder.state === 'recording') recorder.stop() }
      recorder.ondataavailable = event => parts.push(event.data)
      recorder.start()
      const timer = window.setInterval(() => {
        analyser.getFloatTimeDomainData(samples)
        const rms = Math.sqrt(samples.reduce((sum, s) => sum + s * s, 0) / samples.length)
        const state = gate.update(rms, performance.now() - start)
        if (state !== 'listen') { timeout = state === 'timeout'; stop() }
      }, 60)
      signal.addEventListener('abort', stop, { once: true })
      const cleanup = () => {
        window.clearInterval(timer)
        signal.removeEventListener('abort', stop)
      }
      recorder.onstop = () => { cleanup(); resolve(timeout ? null : new Blob(parts, { type: recorder.mimeType })) }
      recorder.onerror = () => { cleanup(); reject(Error(micErrorText(null))) }
    })
    signal.throwIfAborted()
    return audio
  } finally {
    stream.getTracks().forEach(track => track.stop())
    await context?.close()
  }
}

export function speak(text: string, voice: SpeechSynthesisVoice, signal: AbortSignal, rate = 1) {
  signal.throwIfAborted()
  return new Promise<void>((resolve, reject) => {
    const speech = new SpeechSynthesisUtterance(text)
    speech.voice = voice
    speech.lang = voice.lang
    speech.rate = rate
    const cancel = () => { cleanup(); window.speechSynthesis.cancel(); resolve() }
    // a voice that hangs reports nothing: only then, and not in the middle of a long text
    const timer = window.setTimeout(() => {
      cleanup()
      window.speechSynthesis.cancel()
      reject(Error(t('work.error.speech')))
    }, Math.max(120_000, text.length * 200 / rate))
    const cleanup = () => { clearTimeout(timer); signal.removeEventListener('abort', cancel) }
    speech.onend = () => { cleanup(); resolve() }
    speech.onerror = () => { cleanup(); reject(Error(t('work.error.speech'))) }
    signal.addEventListener('abort', cancel, { once: true })
    window.speechSynthesis.speak(speech)
  })
}

/** Why a conversation ended by itself, null: it was stopped. */
export type Ending = 'silence' | 'unclear' | 'full'

export async function converse(signal: AbortSignal, voice: SpeechSynthesisVoice | string, instruction: string,
  update: (phase: 'listen' | 'think' | 'speak' | 'again', text?: string) => void, cpu = '', speed = 1): Promise<Ending | null> {
  if (typeof voice !== 'string' && !voice.localService) return null
  const turns: string[] = []
  window.speechSynthesis?.cancel()
  let unclear = 0
  for (let i = 0; i < 10; ) {
    if (signal.aborted || document.hidden) return null
    if (!unclear) update('listen')
    const audio = await listen(signal)
    if (!audio) return 'silence'
    update('think')
    const { wav } = await recordingToWav(audio)
    const { text } = await transcribe(wav, cpu, signal)
    if (!text.trim()) {
      // A cough or a mumble: ask again instead of ending without a word
      if (++unclear === 3) return 'unclear'
      update('again')
      continue
    }
    unclear = 0
    i++
    update('think', text)
    turns.push('User: ' + text)
    const reply = (await runStep({ instruction, text: turns.slice(-9).join('\n').slice(-12000) }, signal)).text
    turns.push('Assistant: ' + reply)
    update('speak', reply)
    const aloud = speechText(reply)
    if (typeof voice === 'string') await playSpeech(aloud, voice, speed, signal)
    else await speak(aloud, voice, signal, speed)
  }
  return 'full'
}
