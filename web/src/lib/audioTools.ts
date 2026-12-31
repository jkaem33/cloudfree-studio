import { api, request } from '../api/client'
import { encodeWav } from './dictation'
import { refuseLong } from './mediaLength'
import { t } from '../i18n'

const root = '/api/workspace/audio/'

/** Sound of at most `seconds`; `long` is the text for more. The browser's own message for a file it cannot
 *  read ("EncodingError", "Decoding failed") says nothing to a person. */
export async function decodeAudio(context: BaseAudioContext, file: Blob, seconds: number, long: string) {
  await refuseLong(file, seconds, long, t('work.error.audioFile'))
  let decoded: AudioBuffer
  try { decoded = await context.decodeAudioData(await file.arrayBuffer()) }
  catch { throw Error(t('work.error.audioFile')) }
  if (decoded.duration > seconds) throw Error(long)
  return decoded
}

export async function separateMusic(file: File, signal: AbortSignal, model = 'spleeter-2stems') {
  if (file.size > 100_000_000) throw Error(t('work.error.musicLimit'))
  const context = new OfflineAudioContext(2, 1, 44100)
  const decoded = await decodeAudio(context, file, 300, t('work.error.musicLimit'))
  if (decoded.duration < 1) throw Error(t('work.error.musicLimit'))
  signal.throwIfAborted()
  const pcm = new Int16Array(decoded.length * 2)
  for (let channel = 0; channel < 2; channel++) {
    const samples = decoded.getChannelData(Math.min(channel, decoded.numberOfChannels - 1))
    for (let i = 0; i < samples.length; i++) pcm[i*2+channel] = Math.max(-1, Math.min(1, samples[i])) * 32767
  }
  const res = await request(root + 'music?model=' + encodeURIComponent(model), { method: 'POST', signal, body: pcm.buffer,
    headers: {'Content-Type': 'application/octet-stream'} })
  return res.blob()
}
export async function speechBlob(text: string, voice: string, speed: number, signal: AbortSignal) {
  const res = await request(root + 'tts', { method: 'POST', signal, body: JSON.stringify({ text, voice, speed }) })
  return res.blob()
}

export async function transcribe(wav: Blob, cpu: string, signal: AbortSignal): Promise<{text: string}> {
  if (!cpu) return api.dictate(wav, 'auto', signal)
  return (await request(root + 'transcribe?model=' + encodeURIComponent(cpu), { method: 'POST', signal, headers: {'Content-Type':'audio/wav'}, body: wav })).json()
}

export async function turns(data: Float32Array, count: number, signal: AbortSignal):
  Promise<{start: number; end: number; speaker: number}[]> {
  const response = await request(root + 'speakers?count=' + count, {
    method: 'POST', headers: {'Content-Type':'audio/wav'}, signal, body: encodeWav(data),
  })
  return (await response.json()).turns
}

/** The server reads this much aloud at once. */
export const SPEECH_CHARS = 4000

/** A long text in pieces the server takes, cut at the end of a sentence, or else between two words. */
export const speechPieces = (text: string, most = SPEECH_CHARS) =>
  (text.match(new RegExp(`[\\s\\S]{1,${most - 1}}(?:[.!?…](?=\\s)|\\n|$)|[\\s\\S]{1,${most - 1}}(?:\\s|$)|[\\s\\S]{1,${most}}`, 'g')) ?? []).filter((piece) => piece.trim())

export async function playSpeech(text: string, voice: string, speed: number, signal: AbortSignal) {
  for (const piece of speechPieces(text)) {
    if (signal.aborted) return
    await playBlob(await speechBlob(piece, voice, speed, signal), signal)
  }
}

/** Plays a finished recording to its end; the signal stops it. */
export async function playBlob(blob: Blob, signal: AbortSignal) {
  signal.throwIfAborted()
  const url = URL.createObjectURL(blob)
  const audio = new Audio(url)
  const abort = () => { audio.pause(); audio.onended?.(new Event('ended')) }
  try {
    await new Promise<void>((resolve, reject) => {
      audio.onended = () => resolve()
      audio.onerror = () => reject(Error(t('work.error.playback')))
      signal.addEventListener('abort', abort, {once: true})
      audio.play().catch(() => reject(Error(t('work.error.playback'))))
    })
  } finally {
    signal.removeEventListener('abort', abort)
    URL.revokeObjectURL(url)
  }
}
