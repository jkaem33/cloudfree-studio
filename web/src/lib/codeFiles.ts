import { HIGHLIGHT_MAX_CHARS } from './highlight'
import { runStep } from './step'
import { t } from '../i18n'

export const MAX_FILES = 12
/** The highlighter and an answer that repeats the whole file set the limit. */
export const MAX_CHARS = HIGHLIGHT_MAX_CHARS

export interface CodeFile {
  name: string
  /** With \n as the line end, like the text field and the model write it. So are the other texts here. */
  text: string
  /** The file as it was opened, with its own line ends and byte order mark. */
  source: string
  /** Contents of the file on disk, as opened or last saved. */
  saved: string
  proposal?: string
  /** Contents before the last accepted proposal. */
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

/** Asks the model for the whole changed file. A long file takes several answers; half a file is an error. */
export async function propose(file: CodeFile, task: string, signal: AbortSignal, model?: string): Promise<string> {
  const step = { instruction: t('work.code.prompt') + '\n\n' + file.name + ': ' + task, text: file.text, profile: 'praezise', ...(model && { model }) }
  let answer = await runStep(step, signal)
  for (let round = 0; answer.truncated && round < 8; round++) answer = await runStep(step, signal, answer.text)
  if (answer.truncated) throw Error(t('work.code.unfinished', { name: file.name }))
  if (!answer.text.trim()) throw Error(t('work.error.silentRole', { role: file.name }))
  return fileFromAnswer(answer.text, file.text)
}
