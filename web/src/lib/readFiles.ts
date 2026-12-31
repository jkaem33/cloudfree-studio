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

const ITEM = /^(?:[-–•*·▪‣◦]|\(?\d{1,3}[.)]|\(?[a-z]\)|§)\s/
const PAGE_NUMBER = /^(?:[-–]\s*)?(?:Seite|Page)?\s*\d{1,4}(?:\s*(?:von|of|\/)\s*\d{1,4})?(?:\s*[-–])?$/i

/** The lines of a page end where the paper does. This joins them to paragraphs again: where the next word would still have
 * fitted, somebody began a new one. */
function unwrapped(text: string): string {
  const lines = text.split('\n').map(line => line.trim())
  const kept = lines.filter((line, i) => !(PAGE_NUMBER.test(line) && (!lines[i - 1] || !lines[i + 1]))) // at the edge of a page
  const lengths = kept.filter(Boolean).map(line => line.length).sort((a, b) => a - b)
  const full = lengths[Math.floor(lengths.length * 0.9)] ?? 0
  const out: string[] = []
  let last = ''
  for (const line of kept) {
    if (!line) continue
    const fits = last.length + 1 + line.split(' ', 1)[0].length <= full * 0.92
    if (!last || full < 40 || fits || ITEM.test(line)) out.push(line)
    // "Kleinrepara-|turen" is one word, "Ein-|und Auszug" stays
    else if (/\p{Ll}-$/u.test(last) && /^\p{Ll}/u.test(line) && !/^(?:und|oder|bzw|sowie|bis|and|or|to)\b/.test(line)) out[out.length - 1] = out.at(-1)!.slice(0, -1) + line
    else out[out.length - 1] += ` ${line}`
    last = line
  }
  return out.join('\n')
}

/** Not behind "Nr.", "z. B." or "am 3.". */
const SENTENCE_END = /(?<=(?:\p{L}{4}|\d{4}|[)%€”“"»])[.!?][”“"»)]?)[ ]+(?=[\p{Lu}\d„“"«»(§])/gu

/** Text of a document as the comparison needs it: one sentence per line. Two PDFs of the same contract break their lines
 * elsewhere after one more word, and a paragraph of a Word file is one long line. Tables keep their rows. */
export function sentencesOf(file: File, text: string): string {
  const kind = fileKind(file)
  if (kind !== 'document' && kind !== 'picture') return text
  const office = /\.(docx|xlsx|pptx)$/i.test(file.name)
  return (office ? text : unwrapped(text)).split('\n').map(line => (/\t|\|/.test(line) ? line : line.replace(SENTENCE_END, '\n'))).join('\n')
}

/** Who speaks when: `false` writes everything down as one voice. `model`: the detection of speakers is installed. */
export type Speakers = false | { model: boolean; count: number }

/**
 * The turns of the model as they are written down. People speak at the same time, and one person is found in many short
 * turns: no sound may be written twice, and one person's words belong in one line, up to the 90 seconds Whisper gets.
 */
export function joined(turns: Turn[]): Turn[] {
  const all: Turn[] = []
  for (const turn of turns) {
    const last = all.at(-1)
    if (last && (turn.end - last.end < DIKTAT_RATE * 0.3 || (last.speaker === turn.speaker && turn.end - last.start <= 90 * DIKTAT_RATE)))
      last.end = Math.max(last.end, turn.end)
    else all.push({ ...turn, start: Math.max(turn.start, last?.end ?? 0) })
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
      : speakers.model ? joined(await turns(samples, speakers.count, signal)) : estimateTurns(samples)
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
