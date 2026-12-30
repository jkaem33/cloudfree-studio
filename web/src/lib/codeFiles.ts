import { ApiError } from '../api/client'
import { t } from '../i18n'
import { applyBlocks, EditError, linesOf, parseBlocks } from './editBlocks'
import { runStep, STEP_CHARS } from './step'

export const MAX_FILES = 12
/** The model reads a long file in parts and writes only the changed places, so the length costs time but works. */
export const MAX_CHARS = 300_000
/** Longer files go to the model in parts of about this length. */
const PART_CHARS = 40_000
/** Up to here the model may write the whole file when it does not manage the places. */
const WHOLE_CHARS = 12_000
const TRIES = 3

export interface CodeFile {
  name: string
  /** With \n as the line end, like the text field and the model write it. So are the other texts here. */
  text: string
  /** The file as it was opened, with its own line ends and byte order mark. */
  source: string
  /** Contents of the file on disk, as opened or last saved. */
  saved: string
  proposal?: string
  /** Contents before the last accepted proposal, until the person types. Every earlier state: codeStates.ts. */
  undo?: string
}

const MARK = '\uFEFF'
const plain = (text: string) => text.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n')

/** The text of a file, with its byte order mark. A file in another encoding would lose characters when it is saved. */
export async function readFile(file: File): Promise<string> {
  const bytes = await file.arrayBuffer()
  try {
    return new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes)
  } catch {
    throw Error(t('work.code.encoding', { name: file.name }))
  }
}

export function openFile(name: string, source: string): CodeFile {
  const text = plain(source)
  return { name, source, text, saved: text }
}

/** What is saved: an unchanged file as it was, a changed one with the line end most of its lines had. */
export function fileText({ text, source }: CodeFile): string {
  if (text === plain(source)) return source
  const ends = source.match(/\r\n?|\n/g) ?? []
  const count = (end: string) => ends.filter(e => e === end).length
  const [end] = ['\n', '\r\n', '\r'].sort((a, b) => count(b) - count(a))
  return (source.startsWith(MARK) ? MARK : '') + text.replaceAll('\n', end)
}

/** The file from an answer: without a code fence around it. */
export function fileFromAnswer(answer: string, original: string): string {
  answer = plain(answer)
  const fence = /^\s*(`{3,}|~{3,})[^\n]*\n([\s\S]*?)\n?\1\s*$/.exec(answer)
  // a file that itself starts with a fence (Markdown) keeps it
  let text = fence && !/^\s*(`{3,}|~{3,})/.test(original) ? fence[2] : answer
  if (original.endsWith('\n') && !text.endsWith('\n')) text += '\n'
  return text
}

/** Only the changed places. English, like every prompt that fixes a format: small models keep to it better. */
const PLACES = `You edit one file of a project. Change only what the task asks for and keep the style of the file. Do not write the file again: write only the places that change, one block for each, and nothing else:

<<<<<<< SEARCH
the old lines, copied exactly from the file
=======
the new lines
>>>>>>> REPLACE

Copy only as many lines into SEARCH as you need so that they fit exactly one place, with their indentation. For a new place, take the line before it into both parts. To remove lines, leave the new lines out. If nothing has to change, answer only: NO CHANGES`

/** What the person wrote about a line of a proposal. */
export interface LineComment { side: 'new' | 'old'; line: number; quote: string; text: string }

export interface ProposeOptions {
  model?: string
  /** The proposal the comments are about; without comments the file itself. */
  base?: string
  comments?: LineComment[]
  /** Called before each part of a long file. */
  part?: (n: number, of: number) => void
}

/** A text in parts of about `size` characters, cut between lines and rather at an empty one. */
export function partsOf(text: string, size: number): string[] {
  const parts: string[] = []
  while (text.length > size) {
    const start = text.slice(0, size)
    const empty = start.lastIndexOf('\n\n'), end = start.lastIndexOf('\n')
    const cut = empty > size * 0.7 ? empty + 2 : end > 0 ? end + 1 : text.indexOf('\n', size) + 1
    if (!cut) break // one endless line
    parts.push(text.slice(0, cut))
    text = text.slice(cut)
  }
  return text || !parts.length ? [...parts, text] : parts
}

/** Most of the old lines come back: a model that wrote the whole file although it was asked for the places. */
function isWhole(answer: string, original: string): boolean {
  const old = linesOf(original).map(line => line.trim()).filter(Boolean)
  const now = new Set(linesOf(answer).map(line => line.trim()))
  return old.length > 0 && old.filter(line => now.has(line)).length >= old.length * 0.7
}

/**
 * Asks the model for a changed file. It writes the changed places (editBlocks.ts); if they do not fit, it reads why
 * and tries again, and a small file may then come back as a whole. A long file is read in parts. Half an answer is an error.
 */
export async function propose(file: CodeFile, task: string, signal: AbortSignal, { model, base = file.text, comments = [], part }: ProposeOptions = {}): Promise<string> {
  async function complete(instruction: string, text: string): Promise<string> {
    const step = { instruction, text: text || '(The file is empty.)', profile: 'praezise', ...(model && { model }) }
    let answer = await runStep(step, signal)
    for (let round = 0; answer.truncated && round < 8; round++) answer = await runStep(step, signal, answer.text)
    if (answer.truncated) throw Error(t('work.code.unfinished', { name: file.name }))
    if (!answer.text.trim()) throw Error(t('work.error.silentRole', { role: file.name }))
    return plain(answer.text)
  }
  const wish = `${file.name}: ${task}`
  const whole = async (text: string, about: string) => fileFromAnswer(await complete(t('work.code.prompt') + '\n\n' + wish + about, text), text)
  if (!base.trim()) return whole(base, '')

  const notes = (rows: LineComment[]) => rows.length
    ? '\n\nThe file already has your changes. The person looked at them and wants this corrected, and nothing else:\n'
      + rows.map(c => `- ${c.side === 'old' ? 'the line you removed or changed, ' : ''}"${c.quote.trim().slice(0, 120)}": ${c.text}`).join('\n').slice(0, 1500)
    : ''
  async function change(text: string, place: string, rows: LineComment[]): Promise<string> {
    let hint = ''
    for (let round = 0; round < TRIES; round++) {
      const answer = await complete(`${PLACES}\n\n${place}Task for ${wish.slice(0, 1800)}${notes(rows)}${hint}`, text)
      if (/^\W*NO CHANGES\W*$/i.test(answer)) return text
      try {
        const blocks = parseBlocks(answer)
        if (blocks.length) return applyBlocks(text, blocks)
        if (!place && text.length <= WHOLE_CHARS && isWhole(answer, text)) return fileFromAnswer(answer, text)
        throw new EditError('There was no SEARCH block in it.')
      } catch (e) {
        if (!(e instanceof EditError)) throw e
        hint = '\n\nYour last answer could not be used: ' + e.message.slice(0, 500)
      }
    }
    if (!place && text.length <= WHOLE_CHARS) return whole(text, notes(rows))
    throw Error(t('agent.code.noFit', { name: file.name }))
  }

  for (let size = PART_CHARS; ; size /= 2) {
    const parts = partsOf(base, size)
    if (parts.some(one => one.length > STEP_CHARS)) throw Error(t('agent.code.longLine', { name: file.name }))
    try {
      const done: string[] = []
      for (const [n, text] of parts.entries()) {
        const here = comments.filter(c => text.includes(c.quote)), somewhere = comments.filter(c => !parts.some(one => one.includes(c.quote)))
        if (comments.length && !here.length && !somewhere.length) {
          done.push(text)
          continue
        }
        if (parts.length > 1) part?.(n + 1, parts.length)
        done.push(await change(text, parts.length > 1 ? `The file is long. This is part ${n + 1} of ${parts.length}; what is missing here stands in the other parts. ` : '',
          [...here, ...somewhere]))
      }
      return done.join('')
    } catch (e) {
      // the chat model has less room than a part needs
      if (!(e instanceof ApiError && e.status === 400) || size < 5000) throw e
    }
  }
}
