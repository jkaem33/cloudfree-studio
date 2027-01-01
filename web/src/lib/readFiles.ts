import { api, ApiError, request } from '../api/client'
import { formatNumber, t } from '../i18n'
import { decodeAudio, transcribe, turns } from './audioTools'
import { DIKTAT_RATE, encodeWav, longEnough, toMono16k } from './dictation'
import { estimateTurns, type Turn } from './speakers'
import { readText, type Encoding } from './textFile'
import { speechParts } from './timeline'

/** Files a tool can turn into text. A person chooses "a file", not a way of reading it. */
export type FileKind = 'text' | 'document' | 'picture' | 'audio' | 'other'

const TEXT = /\.(md|txt|css|html?|py|jsx?|tsx?|json|csv|xml|ya?ml|log|srt|vtt)$/i
const AUDIO = /\.(wav|mp3|m4a|aac|ogg|oga|opus|flac|webm)$/i
export const TEXT_FILES = '.txt,.md,.csv,.json,.html,.css,.js,.ts,.py,.xml,.yaml,.log,.srt'
/** What a tool can change and give back: a text as it was, a letter as a new Word file. */
export const CHANGEABLE_FILES = TEXT_FILES + ',.docx,.doc,.odt,.rtf,.pdf'
export const READABLE_FILES = TEXT_FILES + ',.pdf,.docx,.doc,.odt,.rtf,.xlsx,.ods,.pptx,.odp,image/*,audio/*'
/** Files of programs people know that Studio cannot read: the server says for each what helps (SAVE_AS in documents.py; a test
 * compares them). */
export const SAVE_AS_FILES = 'dot docm dotx dotm wps wpd xls xlt xlsm xlsb xltx xltm ppt pps pot pptm ppsx potx ott ots otp fodt fods fodp sxw sxc sxi pages numbers key'
const SAVE_AS = new RegExp(`\\.(${SAVE_AS_FILES.replaceAll(' ', '|')})$`, 'i')
const OFFICE = /\.(docx?|odt|rtf|xlsx|ods|pptx|odp)$/i


export function fileKind(file: File): FileKind {
  if (file.type.startsWith('audio/') || AUDIO.test(file.name)) return 'audio'
  if (file.type.startsWith('image/')) return 'picture'
  if (file.type === 'application/pdf' || /\.pdf$/i.test(file.name) || OFFICE.test(file.name) || SAVE_AS.test(file.name)) return 'document'
  return TEXT.test(file.name) || file.type.startsWith('text/') ? 'text' : 'other'
}

/** The words in a picture or a scanned PDF. */
export async function recognize(file: File, signal?: AbortSignal): Promise<string> {
  return (await (await request('/api/workspace/vision/ocr', {
    method: 'POST', signal, body: file, headers: { 'Content-Type': 'application/octet-stream' },
  })).json()).text
}

/** Text of a file that is not a recording. `noVision`: why no text can be read from pictures, null: it can.
 * `stored` hears how a text file keeps its letters. */
export async function textOf(file: File, noVision: string | null, signal?: AbortSignal, maxText = .4e6, stored?: (encoding: Encoding) => void): Promise<string> {
  const kind = fileKind(file), scan = kind === 'picture' || file.type === 'application/pdf' || /\.pdf$/i.test(file.name)
  const limit = kind === 'text' || kind === 'other' ? maxText : 20 * 1024 ** 2
  if (file.size > limit) throw Error(t('work.texts.fileTooLarge', { mb: kind === 'text' || kind === 'other' ? formatNumber(limit / 1e6) : 20 }))
  if (kind === 'document') {
    try {
      const { text, truncated } = await api.documentText(file, signal)
      if (truncated) throw Error(t('work.texts.tooLarge'))
      return withoutPageNumbers(text.split('\n\f\n')).join('\n\n')
    } catch (e) {
      // a scanned PDF has no text of its own: it is read like a picture
      if (!scan || noVision || !(e instanceof ApiError && e.code === 'scan')) throw e
      signal?.throwIfAborted()
      return withoutPageNumbers((await recognize(file, signal)).split(/\n\n(?=\[\d{1,3}\]\n)/)).join('\n\n')
    }
  }
  if (kind === 'picture') {
    if (noVision) throw Error(noVision)
    return recognize(file, signal)
  }
  const { text, encoding } = readText(await file.arrayBuffer())
  if (text.includes('\0')) throw Error(t('work.texts.kinds'))
  stored?.(encoding)
  return text
}

const PAGE_NUMBER = /^[\s|·•\p{Pd}\p{Co}]*(Seite|Page)?\s*(\d{1,4})(?:\s*(?:von|of|\/)\s*(\d{1,4}))?[\s|·•\p{Pd}\p{Co}]*$/iu

/** The pages without their numbers. A number alone at the edge of a page can also be an amount: only what says so or counts up
 * from page to page is a page number. */
export function withoutPageNumbers(pages: string[]): string[] {
  const split = pages.map((page) => page.split('\n'))
  for (const edge of ['top', 'bottom'] as const) {
    const found = split.map((lines, page) => {
      const at = edge === 'top' ? lines.findIndex((line) => line.trim()) : lines.findLastIndex((line) => line.trim())
      const [, word, number, of] = PAGE_NUMBER.exec(lines[at]?.trim() ?? '') ?? []
      const ahead = number ? Number(number) - page : NaN
      return { at, says: !!word || (ahead === 1 && Number(of) === pages.length), ahead }
    })
    found.forEach(({ at, says, ahead }, page) => {
      if (says || found.some((other, i) => i !== page && other.ahead === ahead)) split[page].splice(at, 1)
    })
  }
  return split.map((lines) => lines.join('\n'))
}

const BULLET = /^(?:[•*·▪‣◦]|\(?\d{1,3}\)|\(?[a-z]\))\s/
/** "3. Werktag", "§ 543 BGB" and "– soweit" also start a line because the one before was full. */
const ITEM = /^(?:(\d{1,3})\.|§|([-–]))\s/
const SHORT = 'vgl gem nr abs art ziff bzw ca ggf inkl zzgl dr hr fr st str tel mio mrd mr mrs ms no sec cf'.split(' ')
/** Not behind "Nr.", "z. B." and "am 3.". */
const WHOLE = String.raw`(?<!(?:^|[\s(.])(?:\p{L}|\d{1,3}|${SHORT.flatMap((word) => [word, word[0].toUpperCase() + word.slice(1)]).join('|')})\.)`
const SENTENCE = new RegExp(String.raw`[.!?:;]["”“»)]?${WHOLE}$`, 'u')
const SENTENCE_END = new RegExp(String.raw`(?<=[^\s.][.!?][”“"»)]?)${WHOLE} +(?=[\p{Lu}\d„“"«»(§])`, 'gu')
const ORDINAL = /(?:^|\s)(?:zu[mr]|[ai]m|bis|vo[mr]|nach|seit|ab|de[mnrs]|die|das|jede[mnrs]?|und|oder)$/i

/** Whether a line below a full one begins something new. `before`: the paragraph up to there. */
function begins(line: string, before: string): boolean {
  if (BULLET.test(line)) return true
  const [item, number, dash] = ITEM.exec(line) ?? []
  if (!item) return false
  if (SENTENCE.test(before)) return true
  // the next one of a list whose items end without a full stop
  return number ? before.startsWith(`${Number(number) - 1}. `) && !ORDINAL.test(before) : !!dash && before.startsWith(item)
}

/** The lines of a page end where the paper does. This joins them to paragraphs again: where the next word would still have
 * fitted, somebody began a new one. */
export function unwrapped(text: string): string {
  // "ﬂ" is one sign in many PDFs and two letters in the Word file
  const lines = text.replace(/[\ufb00-\ufb06]/g, sign => sign.normalize('NFKC')).split('\n').map(line => line.trim()).filter(Boolean)
  const lengths = lines.map(line => line.length).sort((a, b) => a - b)
  const full = lengths[Math.floor(lengths.length * 0.9)] ?? 0
  const out: string[] = []
  let last = ''
  for (const line of lines) {
    // wide letters fill a line sooner: a small letter in the middle of a sentence needs more room to count as a beginning
    const fits = last.length + 1 + line.split(' ', 1)[0].length <= full * (/^\p{Ll}/u.test(line) && !SENTENCE.test(last) ? 0.8 : 0.92)
    if (!last || full < 40 || fits || begins(line, out.at(-1)!)) out.push(line)
    // "Kleinrepara-|turen" is one word, "Ein-|und Auszug" stays
    else if (/\p{Ll}-$/u.test(last) && /^\p{Ll}/u.test(line) && !/^(?:und|oder|bzw|sowie|bis|and|or|to)\b/.test(line)) out[out.length - 1] = out.at(-1)!.slice(0, -1) + line
    else out[out.length - 1] += ` ${line}`
    last = line
  }
  return out.join('\n')
}

/** Text of a document as the comparison needs it: one sentence per line. Two PDFs of the same contract break their lines
 * elsewhere after one more word, and a paragraph of a Word file is one long line. Tables keep their rows. */
export function sentencesOf(file: File, text: string): string {
  const kind = fileKind(file)
  if (kind !== 'document' && kind !== 'picture') return text
  return (OFFICE.test(file.name) ? text : unwrapped(text)).split('\n').map(line => (/\t|\|/.test(line) ? line : line.replace(SENTENCE_END, '\n'))).join('\n')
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
