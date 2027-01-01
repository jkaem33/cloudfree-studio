import { api, request } from '../api/client'
import { formatNumber, t } from '../i18n'
import { decodeAudio, transcribe, turns } from './audioTools'
import { DIKTAT_RATE, encodeWav, longEnough, toMono16k } from './dictation'
import { estimateTurns, type Turn } from './speakers'
import { speechParts } from './timeline'

/** Files a tool can turn into text. A person chooses "a file", not a way of reading it. */
export type FileKind = 'text' | 'document' | 'picture' | 'audio' | 'other'

const TEXT = /\.(md|txt|css|html?|py|jsx?|tsx?|json|csv|xml|ya?ml|log|srt|vtt)$/i
const AUDIO = /\.(wav|mp3|m4a|aac|ogg|oga|opus|flac|webm)$/i
export const TEXT_FILES = '.txt,.md,.csv,.json,.html,.css,.js,.ts,.py,.xml,.yaml,.log,.srt'
export const READABLE_FILES = TEXT_FILES + ',.pdf,.docx,.xlsx,.pptx,image/*,audio/*'

export function fileKind(file: File): FileKind {
  if (file.type.startsWith('audio/') || AUDIO.test(file.name)) return 'audio'
  if (file.type.startsWith('image/')) return 'picture'
  if (file.type === 'application/pdf' || /\.(pdf|docx|xlsx|pptx)$/i.test(file.name)) return 'document'
  return TEXT.test(file.name) || file.type.startsWith('text/') ? 'text' : 'other'
}

/** The words in a picture or a scanned PDF. */
export async function recognize(file: File, signal?: AbortSignal): Promise<string> {
  return (await (await request('/api/workspace/vision/ocr', {
    method: 'POST', signal, body: file, headers: { 'Content-Type': 'application/octet-stream' },
  })).json()).text
}

/** Text of a file that is not a recording. `noVision`: why no text can be read from pictures, null: it can. */
export async function textOf(file: File, noVision: string | null, signal?: AbortSignal, maxText = .4e6): Promise<string> {
  const kind = fileKind(file), scan = kind === 'picture' || file.type === 'application/pdf' || /\.pdf$/i.test(file.name)
  const limit = kind === 'text' || kind === 'other' ? maxText : 20 * 1024 ** 2
  if (file.size > limit) throw Error(t('work.texts.fileTooLarge', { mb: kind === 'text' || kind === 'other' ? formatNumber(limit / 1e6) : 20 }))
  if (kind === 'document') {
    try {
      const { text, truncated } = await api.documentText(file, signal)
      if (truncated) throw Error(t('work.texts.tooLarge'))
      return text
    } catch (e) {
      // a scanned PDF has no text of its own: it is read like a picture
      if (!scan || noVision) throw e
      signal?.throwIfAborted()
      return recognize(file, signal)
    }
  }
  if (kind === 'picture') {
    if (noVision) throw Error(noVision)
    return recognize(file, signal)
  }
  const text = await file.text()
  if (text.includes('\0')) throw Error(t('work.texts.kinds'))
  return text
}

/** Who speaks when: `false` writes everything down as one voice. `model`: the detection of speakers is installed. */
export type Speakers = false | { model: boolean; count: number }

/**
 * Where one turn ends and the next begins, although both claim the same sound. The model is not exact to the word, and the
 * end of a turn often reaches into the first word of the next one: the quietest moment from a little before it.
 */
function border(samples: Float32Array, last: Turn, next: Turn): number {
  const step = DIKTAT_RATE / 100, wide = 5 * step
  const loud = (at: number) => samples.subarray(Math.max(0, at - wide / 2), at + wide / 2).reduce((sum, x) => sum + x * x, 0)
  let best = next.start, least = loud(best)
  for (let at = Math.max(last.start, next.start - DIKTAT_RATE / 4); at <= last.end; at += step) {
    const level = loud(at)
    if (level < least) { best = at; least = level }
  }
  return best
}

/**
 * The turns of the model as they are written down. People speak at the same time, and one person is found in many short
 * turns: no sound may be written twice, and one person's words belong in one line, up to the 90 seconds Whisper gets.
 */
export function joined(turns: Turn[], samples: Float32Array): Turn[] {
  const all: Turn[] = []
  for (const turn of turns) {
    const last = all.at(-1)
    if (last && (turn.end - last.end < DIKTAT_RATE * 0.3 || (last.speaker === turn.speaker && turn.end - last.start <= 90 * DIKTAT_RATE)))
      last.end = Math.max(last.end, turn.end)
    else {
      const start = last && turn.start < last.end ? last.end = border(samples, last, turn) : turn.start
      all.push({ ...turn, start })
    }
  }
  return all
}

/** Writes a recording down and hands over each part as soon as it is there. */
export async function writeDown(file: File, { recognizer, speakers, signal, progress, add }: {
  recognizer: string; speakers: Speakers; signal: AbortSignal; progress: (text: string) => void; add: (text: string) => void
}) {
  if (file.size > 100_000_000) throw Error(t('models.workspace.audioLimit'))
  const context = new AudioContext()
  try {
    const decoded = await decodeAudio(context, file, 1800, t('models.workspace.audioLimit'))
    const samples = await toMono16k(decoded, 1800)
    // one speaker is known without looking: the model does not keep to the number in a short recording
    const parts = !speakers || (speakers.model && speakers.count === 1) ? [{ start: 0, end: samples.length, speaker: speakers ? 1 : 0 }]
      : speakers.model ? joined(await turns(samples, speakers.count, signal), samples) : estimateTurns(samples)
    if (!parts.length) throw Error(t('models.workspace.audioNone'))
    let heard = false
    for (const turn of parts) {
      // Whisper gets at most 90 seconds at once. The cut is where it is quietest, not inside a word.
      for (const { from, to } of speechParts(samples.subarray(turn.start, turn.end), DIKTAT_RATE, 90)) {
        signal.throwIfAborted()
        const at = turn.start + from
        progress(t('work.sound.writing', { percent: Math.round(at / samples.length * 100) }))
        const { text } = await transcribe(encodeWav(longEnough(samples.subarray(at, turn.start + to))), recognizer, signal)
        if (!text) continue
        heard = true
        add((speakers ? `[${Math.floor(at / DIKTAT_RATE)} s · ${t('models.workspace.speaker')} ${turn.speaker || '?'}] ` : '') + text)
      }
    }
    if (!heard) throw Error(t('models.workspace.audioNone'))
  } finally { await context.close() }
}
