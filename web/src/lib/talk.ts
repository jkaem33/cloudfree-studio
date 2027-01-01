/**
 * A spoken conversation in the chat: listen, write down, send as a normal message, read the answer
 * aloud while it is still being written, listen again. The parts that touch the computer (microphone,
 * Whisper, the voice, the chat) come from outside, so this file holds only the order of things and
 * the measuring, and can be tested without any of them. Everything runs on this computer.
 */
import { plainChoices, settleChoice } from './choice'

/** Nobody spoke for this long: the microphone closes. */
export const SILENCE_MS = 30_000
/** Quiet for this long after speaking: the sentence is over. */
const PAUSE_MS = 1000
/** Longer than this in one go does not fit into one transcription (120 seconds). */
const LONGEST_MS = 110_000

export type Heard = 'wait' | 'speaking' | 'done' | 'silence'

/**
 * Is somebody speaking, and are they done? Follows the noise of the room, so a fan does not count as
 * a voice. One call per measurement, with the level (root mean square, 0…1) and the time in ms.
 */
export class SpeechGate {
  private floor = 0.01
  private voiced = 0
  private last = 0
  private begun = 0

  /** `already`: the person is speaking (they interrupted the reading). */
  constructor(already?: number) {
    if (already !== undefined) { this.voiced = 3; this.last = this.begun = already }
  }

  hear(level: number, ms: number): Heard {
    this.floor = level < this.floor ? level : this.floor + (level - this.floor) * 0.004
    if (level > Math.min(0.05, Math.max(0.012, this.floor * 3))) {
      this.voiced++
      this.last = ms
      if (this.voiced === 3) this.begun = ms
    } else if (this.voiced < 3 && ms - this.last > 600) this.voiced = 0 // a click or a bang, not a voice
    if (this.voiced < 3) return ms > SILENCE_MS ? 'silence' : 'wait'
    return ms - this.last > PAUSE_MS || ms - this.begun > LONGEST_MS ? 'done' : 'speaking'
  }
}

/**
 * Does somebody speak over the reading? The loudspeaker is in the microphone too, so the voice has to
 * be clearly louder than what came in while only Studio was talking, and for a quarter of a second.
 */
export class InterruptGate {
  private echo = 0
  private loud = 0
  private quiet = 0

  hear(level: number, ms: number): 'no' | 'maybe' | 'yes' {
    if (ms < 500) {
      this.echo = Math.max(this.echo, level)
      return 'no'
    }
    if (level > Math.max(0.04, this.echo * 1.8)) {
      this.quiet = 0
      return ++this.loud >= 5 ? 'yes' : 'maybe'
    }
    if (++this.quiet > 5) this.loud = 0
    return this.loud ? 'maybe' : 'no'
  }
}

/* ---------- what can be read aloud ---------- */

export interface Notes { code: string; table: string }

/** What the dot belongs to: "Dr.", "14. März", also in bold ("**14. März**"), escaped ("14\. März") and in "13./14. März". */
const SHORT_FORMS = /(?:^|[\s(„“"*_[]|[-–/](?=\d))(?:\p{L}|\d+|Dr|Prof|Hr|Fr|Mr|Mrs|Ms|St|Nr|No|ca|bzw|usw|etc|vgl|evtl|ggf|inkl|zzgl|max|min|Abs|Art|Bd|Tel|Str|vs|approx|e\.g|i\.e|z\.\s?B|d\.\s?h|u\.\s?a)\\?$/iu

/** End of the first sentence (or line) in `text`, -1 while it is not complete. */
function sentenceEnd(text: string, final: boolean): number {
  // Every row of marks is looked at once, and only what stands right before it: this runs again and again
  // while the answer grows, and an answer can be one long row of dots
  const marks = /[.!?…:]+["'”“’»)\]*_]*|\n/gu
  for (let m; (m = marks.exec(text)); ) {
    const end = m.index + m[0].length
    if (m[0] === '\n') return end
    if (!/\s/.test(text.charAt(end))) continue
    if (m[0].startsWith('.') && SHORT_FORMS.test(text.slice(Math.max(0, m.index - 40), m.index))) continue
    return end
  }
  return final && text ? text.length : -1
}

/**
 * Where a statement comes from: "[W1]", "[1]", "[W1, W3]", "[^2]", also with a link behind it. Plain numbers in a row
 * ("[1, 2, 3]") and "list[0]" are what the answer says: Studio's own marks have the W.
 */
const SOURCE = String.raw`\[(?:[W^]\d{1,3}(?:\s*[,;]\s*[W^]?\d{1,3})*|[1-9]\d{0,2})\](?:\([^()\s]*\))?`
/** With the space before it and the round brackets around it, which would stay empty. Code comes first: it stays whole. */
const SOURCES = new RegExp(String.raw`(\x60[^\x60]*\x60)| ?(?:\((?:${SOURCE}[\s,;]*)+\)|${SOURCE})`, 'g')

/** Text without the marks of markdown; what makes no sense aloud goes. A number at the start of a line stays: it can be a date. */
export function plainSpeech(text: string): string {
  return text
    .replace(/!\[[^[\]]*\]\([^()]*(?:\([^()]*\)[^()]*)*\)/g, ' ')
    .replace(SOURCES, '$1')
    .replace(/\[([^[\]]+)\]\([^()]*(?:\([^()]*\)[^()]*)*\)/g, '$1')
    .replace(/<?https?:\/\/[^\s>]+>?/g, (url) => url.replace(/^<?https?:\/\/(?:www\.)?|[/?#].*$|>$/g, ''))
    .replace(/`([^`]*)`/g, '$1')
    .replace(/(\*\*|__|~~)(.*?)\1/g, '$2')
    .replace(/(^|[^\p{L}\p{N}])[*_](?=\S)([^*_]+)(?<=\S)[*_](?![\p{L}\p{N}])/gu, '$1$2')
    // blanks of one line only: `^` stands behind every kind of line end, and a row of them would be read from each one to its end
    .replace(/^[ \t]*(?:#{1,6}|>|[-*+])\s+/gm, '')
    .replace(/^[ \t]*(?:[-*_][ \t]*){3,}$/gm, '')
    // half a pair: a conversation reads sentence by sentence, also inside bold text
    .replace(/(?<![^\s(„“"])\*{1,3}(?=[\p{L}\p{N}(„“"])|(?<=\S)\*{2,3}(?![\p{L}\p{N}])|(?<=[.!?…:])\*(?!\S)/gu, '')
    .replace(/\\([\\`*_{}[\]()#+.!|-])/g, '$1')
    .replace(/\p{Extended_Pictographic}[\u{fe0f}\u{200d}\p{Extended_Pictographic}]*/gu, '')
    .replace(/\s+/g, ' ')
    .trim()
}

/**
 * A finished answer as the voice reads it, for the button, for new answers and for the workspace: no source marks, no
 * markdown, a question with buttons as its list. Every line stays one, the voice pauses there. The words of code and
 * tables are read; a conversation only mentions them (`nextSpeech`).
 */
export function speechText(answer: string): string {
  let code = false
  // `open`: the last line is one of a list, a heading or a table, and has no full stop. An empty line behind it is one for
  // the voice, or all of them are one sentence. Only where a sentence of an entry clearly goes on in the next line it is not.
  let entry = false, open = false, before = ''
  const lines: string[] = []
  for (const line of plainChoices(answer).split('\n')) {
    const fence = /^\s*(?:`{3}|~{3})/.test(line), item = /^\s*(?:[-*+]\s|\d{1,3}[.)]\s)/.test(line), alone = /^\s*(?:#{1,6}\s|\|)/.test(line)
    if (!/^\s+\p{Ll}/u.test(line) || item || before.endsWith('  ') || before.endsWith('\\')) {
      if (open) lines.push('')
      open = false
    }
    if (fence || alone || !/^\s+\S/.test(line)) entry = false
    before = line
    if (fence) code = !code
    else if (code || !line.trim()) lines.push(line)
    else {
      const said = plainSpeech(/^\s*\|/.test(line) ? line.split('|').map((cell) => cell.trim()).filter(Boolean).join(', ') : line)
      if (!/[\p{L}\p{N}]/u.test(said)) continue
      lines.push(said)
      entry ||= item
      open = (entry || alone) && !/[.!?…:;,]["”“»)\]]*$/.test(said)
    }
  }
  // an answer of nothing but signs: the voice has names for some of them
  return lines.join('\n').replace(/\n{3,}/g, '\n\n').trim() || answer
}

/**
 * What a conversation may read of an answer already. A question with buttons is read as its list too, but once the
 * answer is complete: until then its form can still change, and what was read has to stay where it is.
 */
export function readable(answer: string, done: boolean): string {
  if (done) return plainChoices(answer)
  const soFar = settleChoice(answer, true)
  const question = soFar.search(/^[ \t]*(?:`{3,}|~{3,})[ \t]*choice[ \t]*$/im)
  return question < 0 ? soFar : soFar.slice(0, question)
}

/**
 * The next piece to read from an answer that is still growing. `from`: up to there it is read.
 * null: nothing complete yet. Code and tables are only mentioned. The first piece is one sentence, so
 * that the voice starts early; later ones hold what is there, up to `most` characters.
 */
export function nextSpeech(content: string, from: number, final: boolean, notes: Notes, most = 280): { text: string; to: number } | null {
  let at = from
  let said = ''
  while (at < content.length) {
    const rest = content.slice(at)
    const fence = /^[ \t]*(```+|~~~+)[^\n]*\n?/.exec(rest)
    if (fence) {
      const close = new RegExp(`\\n[ \\t]*${fence[1][0]}{${fence[1].length},}[ \\t]*(?:\\n|$)`).exec(rest.slice(fence[1].length))
      if (!close && !final) break
      if (said) break
      return { text: notes.code, to: close ? at + fence[1].length + close.index + close[0].length : content.length }
    }
    if (/^[ \t]*\|/.test(rest)) {
      const rows = /^(?:[ \t]*\|[^\n]*(?:\n|$))+/.exec(rest)![0]
      // the table may go on as long as its last line is the last of the text
      if (!final && at + rows.length === content.length) break
      if (said) break
      return { text: notes.table, to: at + rows.length }
    }
    // a line that could become a code block or a table: wait for more of it
    if (!final && /^[ \t]*[`~|]{0,2}$/.test(rest)) break
    const end = sentenceEnd(rest, final)
    if (end < 0) break
    const next = plainSpeech(rest.slice(0, end))
    if (said && said.length + next.length > most) break
    at += end
    // the entries of a list: without a mark between them they sound like one sentence
    if (/[\p{L}\p{N}]/u.test(next)) said = said ? `${said}${/[\p{L}\p{N}]$/u.test(said) ? ',' : ''} ${next}` : next
    if (said && from === 0) break
  }
  return said ? { text: said, to: at } : at > from ? { text: '', to: at } : null
}

/** Did the microphone only hear what Studio itself was reading? */
export function isEcho(heard: string, read: string): boolean {
  const words = (s: string) => s.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []
  const said = words(heard)
  if (!said.length) return true
  const spoken = new Set(words(read))
  return said.filter((w) => spoken.has(w)).length / said.length >= 0.7
}

/* ---------- the conversation ---------- */

export type TalkPhase = 'listen' | 'understand' | 'think' | 'speak'
/** Said beside the phase: did not understand; heard only the loudspeaker; could not read aloud. */
export type TalkNote = 'again' | 'echo' | 'mute'
export interface TalkState { phase: TalkPhase; heard?: string; note?: TalkNote; detail?: string }
/** Why it ended by itself. null: the person ended it. */
export type TalkEnd = 'silence' | 'unclear' | null

export interface Answer { text: string; done: boolean }
export interface TalkTools {
  ear: {
    /** The recording of what is said next, null when nobody speaks. `on`: go on with an interruption. */
    hear(signal: AbortSignal, on?: boolean): Promise<Blob | null>
    /** Resolves once somebody speaks over the reading; that recording runs on until `hear(signal, true)`. */
    interrupted(signal: AbortSignal): Promise<void>
  }
  write(sound: Blob, signal: AbortSignal): Promise<string>
  /** Sends the message. The answer as it stands, whenever asked; throws when it failed. */
  send(text: string): () => Answer
  /** Stops an answer that is still being written, resolves when the chat is free again. */
  stopAnswer(): Promise<void>
  /** Gets a piece ready (the voice model computes) and hands back how to play it. */
  voice(text: string, signal: AbortSignal): Promise<(signal: AbortSignal) => Promise<void>>
  /** Resolves with a key or the button "Interrupt". */
  key(signal: AbortSignal): Promise<void>
  /** Is speaking over the reading allowed right now? */
  byVoice(): boolean
  /** The microphone hears the loudspeaker: no more interrupting by voice. */
  echo(): void
  notes: Notes
  errorText(err: unknown): string
}

const pause = (ms: number) => new Promise<void>((ok) => setTimeout(ok, ms))

/** Reads the answer piece by piece while it grows, from `from` on; the next piece is computed while one plays. */
async function read(answer: () => Answer, from: number, tools: TalkTools, signal: AbortSignal, speaking: (text: string, at: number) => void) {
  const next = async (): Promise<{ text: string; at: number; play: (signal: AbortSignal) => Promise<void> } | null> => {
    for (;;) {
      signal.throwIfAborted()
      const { text, done } = answer()
      const at = from
      const piece = nextSpeech(text, from, done, tools.notes)
      if (piece) {
        from = piece.to
        if (piece.text) return { text: piece.text, at, play: await tools.voice(piece.text, signal) }
      } else if (done) return null
      else await pause(80)
    }
  }
  let coming = next()
  for (;;) {
    const piece = await coming
    if (!piece) return
    coming = next()
    coming.catch(() => {}) // counts when it is its turn
    speaking(piece.text, piece.at)
    await piece.play(signal)
    signal.throwIfAborted()
  }
}

/**
 * One question and its answer. Ends when the answer is read, or when the person takes over; what they
 * said over the reading comes back as the next question.
 */
async function ask(question: string, tools: TalkTools, signal: AbortSignal, show: (state: TalkState) => void): Promise<{ next?: string; note?: TalkNote; detail?: string }> {
  const answer = tools.send(question)
  let from = 0
  let note: TalkNote | undefined
  show({ phase: 'think', heard: question })
  for (;;) {
    const turn = new AbortController()
    const end = () => turn.abort()
    signal.addEventListener('abort', end, { once: true })
    let reading = ''
    let armed = false
    let who: 'end' | 'voice' | 'key'
    try {
      who = await new Promise((ok, fail) => {
        tools.key(turn.signal).then(() => ok('key'), () => {})
        read(answer, from, tools, turn.signal, (piece, at) => {
          reading = reading ? `${reading} ${piece}` : piece
          from = at
          show({ phase: 'speak', heard: question, note })
          if (armed || !tools.byVoice()) return
          armed = true
          tools.ear.interrupted(turn.signal).then(() => ok('voice'), () => {})
        }).then(() => ok('end'), fail)
      })
    } catch (err) {
      signal.throwIfAborted()
      // a failed answer ends the conversation here; without a voice the answer still stands in the chat
      while (!answer().done) {
        signal.throwIfAborted()
        await pause(100)
      }
      return { note: 'mute', detail: tools.errorText(err) }
    } finally {
      turn.abort()
      signal.removeEventListener('abort', end)
    }
    signal.throwIfAborted()
    if (who === 'end') return {}
    if (who === 'key') {
      await tools.stopAnswer()
      return {}
    }
    show({ phase: 'listen', heard: question })
    const sound = await tools.ear.hear(signal, true)
    signal.throwIfAborted()
    if (sound) {
      show({ phase: 'understand' })
      const text = (await tools.write(sound, signal)).trim()
      if (text && !isEcho(text, reading)) {
        await tools.stopAnswer()
        return { next: text }
      }
      // the loudspeaker, a cough: read on from the sentence that was cut
      if (text) {
        tools.echo()
        note = 'echo'
      }
    }
  }
}

export async function talk(tools: TalkTools, signal: AbortSignal, show: (state: TalkState) => void): Promise<TalkEnd> {
  let unclear = 0
  let last: { next?: string; note?: TalkNote; detail?: string } = {}
  try {
    for (;;) {
      let text = last.next
      if (!text) {
        show({ phase: 'listen', note: last.note, detail: last.detail })
        const sound = await tools.ear.hear(signal)
        signal.throwIfAborted()
        if (!sound) return 'silence'
        show({ phase: 'understand' })
        text = (await tools.write(sound, signal)).trim()
        signal.throwIfAborted()
      }
      if (!text) {
        // a cough or a mumble: say so instead of ending without a word
        if (++unclear === 3) return 'unclear'
        last = { note: 'again' }
        continue
      }
      unclear = 0
      last = await ask(text, tools, signal, show)
    }
  } catch (err) {
    if (signal.aborted) return null
    throw err
  }
}
