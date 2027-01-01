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
  // something stays of the turn before, however short it is: a "Yes" is a line of its own
  const first = Math.max(last.start + 0.3 * DIKTAT_RATE, next.start - DIKTAT_RATE / 4)
  if (first > last.end) return last.end
  let best = Math.max(first, next.start), least = loud(best)
  for (let at = first; at <= last.end; at += step) {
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

/**
 * `now` after a recording was written down again: `fresh`, which stands at its end, goes to the place of what the recording wrote
 * the times before. Only where that stands unchanged, as whole lines and not more often than it was written: everything else is
 * the work of the person.
 */
export function inPlace(now: string, fresh: string, earlier: string[]): string {
  const find = (text: string, words: string) => {
    const at: number[] = [], all = `\n${text}\n`, searched = `\n${words}\n`
    for (let i = all.indexOf(searched); i >= 0; i = all.indexOf(searched, i + 1)) at.push(i)
    return at
  }
  const without = (text: string, at: number, words: string) =>
    [text.slice(0, at).replace(/\n+$/, ''), text.slice(at + words.length).replace(/^\n+/, '')].filter(Boolean).join('\n\n')
  const end = find(now, fresh).at(-1)
  if (end === undefined) return now
  let rest = without(now, end, fresh), placed = false
  for (const words of [...new Set(earlier)].sort((a, b) => b.length - a.length)) {
    const at = find(rest, words)
    // two runs that were stopped at the same place left the same words
    if (at.length > earlier.filter(each => each === words).length) continue
    for (const place of at.reverse()) {
      if (placed || place !== at.at(-1)) rest = without(rest, place, words)
      else rest = rest.slice(0, place) + '\0' + rest.slice(place + words.length)
    }
    placed ||= at.length > 0
  }
  return placed ? rest.replace('\0', () => fresh) : now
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
