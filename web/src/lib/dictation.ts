/**
 * Dictation in the browser on the Mac (localhost is a secure context, so the microphone works):
 * record with MediaRecorder, decode the recording with Web Audio, mix down to mono and resample
 * to 16 kHz in an OfflineAudioContext, and send a 16-bit WAV. No ffmpeg, nothing stored.
 */

import { speechParts } from './timeline'
import { shellApp } from './shellApp'
import { t } from '../i18n'

export const DIKTAT_MAX_SECONDS = 120
export const DIKTAT_RATE = 16_000

/** A recording format this browser can write (Chrome: webm/opus, Safari: mp4/aac). */
export function pickRecorderType(): string | undefined {
  if (typeof MediaRecorder === 'undefined' || typeof MediaRecorder.isTypeSupported !== 'function') return undefined
  for (const t of ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus']) {
    if (MediaRecorder.isTypeSupported(t)) return t
  }
  return undefined
}

/** Can this browser dictate at all (microphone API, recorder, Web Audio)? */
export function canDictate(): boolean {
  return (
    typeof window !== 'undefined' &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof MediaRecorder !== 'undefined' &&
    typeof OfflineAudioContext !== 'undefined' &&
    window.isSecureContext
  )
}

/** Float samples (−1…1, mono or stereo) as a 16-bit PCM WAV. */
export function encodeWav(samples: Float32Array, rate = DIKTAT_RATE, right?: Float32Array): Blob {
  if (right && samples.length !== right.length) throw RangeError()
  const channels = right ? [samples, right] : [samples]
  const bytes = samples.length * 2 * channels.length
  const buf = new ArrayBuffer(44 + bytes)
  const v = new DataView(buf)
  const text = (at: number, s: string) => {
    for (let i = 0; i < s.length; i++) v.setUint8(at + i, s.charCodeAt(i))
  }
  text(0, 'RIFF')
  v.setUint32(4, 36 + bytes, true)
  text(8, 'WAVE')
  text(12, 'fmt ')
  v.setUint32(16, 16, true) // fmt chunk size
  v.setUint16(20, 1, true) // PCM
  v.setUint16(22, channels.length, true)
  v.setUint32(24, rate, true)
  v.setUint32(28, rate * 2 * channels.length, true) // byte rate
  v.setUint16(32, 2 * channels.length, true) // block align
  v.setUint16(34, 16, true) // bits
  text(36, 'data')
  v.setUint32(40, bytes, true)
  let at = 44
  for (let i = 0; i < samples.length; i++) for (const channel of channels) {
    const x = Math.max(-1, Math.min(1, channel[i]))
    v.setInt16(at, x < 0 ? Math.round(x * 0x8000) : Math.round(x * 0x7fff), true)
    at += 2
  }
  return new Blob([buf], { type: 'audio/wav' })
}

/** Decoded recording → mono 16 kHz (the browser resamples, with its own filter). */
export async function toMono16k(buffer: AudioBuffer, maxSeconds = DIKTAT_MAX_SECONDS): Promise<Float32Array> {
  const seconds = Math.min(buffer.duration, maxSeconds)
  const length = Math.max(1, Math.ceil(seconds * DIKTAT_RATE))
  const ctx = new OfflineAudioContext(1, length, DIKTAT_RATE)
  const src = ctx.createBufferSource()
  src.buffer = buffer
  // a mono destination: the graph mixes all channels down (speakers interpretation)
  src.connect(ctx.destination)
  src.start(0)
  const out = await ctx.startRendering()
  return out.getChannelData(0).slice(0, length)
}

/** The recording blob → WAV for /api/diktat. */
export async function recordingToWav(blob: Blob): Promise<{ wav: Blob; seconds: number }> {
  const mono = await decoded(blob, DIKTAT_MAX_SECONDS)
  return { wav: encodeWav(mono), seconds: mono.length / DIKTAT_RATE }
}

/** The same for a part of a long dictation. In a hidden tab it can get longer than the server takes: then in pieces. */
export async function recordingToWavs(blob: Blob, maxSeconds: number): Promise<Blob[]> {
  const mono = await decoded(blob, maxSeconds)
  if (mono.length <= DIKTAT_MAX_SECONDS * DIKTAT_RATE) return [encodeWav(mono)]
  return speechParts(mono, DIKTAT_RATE, 90).map(({ from, to }) => encodeWav(longEnough(mono.subarray(from, to))))
}

/** The server takes nothing below 0.3 s: silence behind a shorter piece. */
export function longEnough(samples: Float32Array): Float32Array {
  if (samples.length >= 4800) return samples
  const padded = new Float32Array(4800)
  padded.set(samples)
  return padded
}

async function decoded(blob: Blob, maxSeconds: number): Promise<Float32Array> {
  const data = await blob.arrayBuffer()
  const ctx = new AudioContext()
  try {
    return await toMono16k(await ctx.decodeAudioData(data), maxSeconds)
  } finally {
    void ctx.close().catch(() => {})
  }
}

/**
 * Put dictated text at the caret (or replace the selection), with a space where the
 * neighbours need one. Returns the new value and where the caret goes.
 */
export function insertDictation(value: string, start: number, end: number, text: string): { value: string; caret: number } {
  const clean = text.trim()
  if (!clean) return { value, caret: end }
  const s = Math.max(0, Math.min(start, value.length))
  const e = Math.max(s, Math.min(end, value.length))
  const before = value.slice(0, s)
  const after = value.slice(e)
  const lead = before && !/\s$/.test(before) ? ' ' : ''
  const trail = after && !/^[\s.,;:!?)]/.test(after) ? ' ' : ''
  const next = before + lead + clean + trail + after
  return { value: next, caret: (before + lead + clean).length }
}

/** Where the microphone is allowed for Studio: in the apps that is up to the system, not to a browser. */
export function micBlockedText(): string {
  const app = shellApp()
  if (app === 'mac') return t('shell.mic.blockedMac')
  if (app === 'desktop') return t(navigator.userAgent.includes('Windows') ? 'shell.mic.blockedWindows' : 'shell.mic.blockedLinux')
  return t('shell.mic.blocked')
}

/** Why nothing can be recorded here at all (`canDictate`), and what helps. */
export function cannotRecordText(): string {
  const app = shellApp()
  return app === 'mac' ? micBlockedText() : t(app ? 'appMore.talk.noMicrophoneApp' : 'appMore.talk.noMicrophone')
}

/** Message in the UI language for a getUserMedia / recorder error. */
export function micErrorText(err: unknown): string {
  const name = err instanceof DOMException || err instanceof Error ? err.name : ''
  if (name === 'NotAllowedError' || name === 'SecurityError') return micBlockedText()
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return t('shell.mic.notFound')
  if (name === 'NotReadableError') return t('shell.mic.busy')
  if (name === 'EncodingError') return t('shell.mic.unreadable')
  return t('shell.mic.failed')
}

/** "0:07" for the running recording. */
export function recordClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
