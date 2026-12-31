import { t } from '../i18n'
import { fileFromAnswer } from './codeFiles'
import { fileKind, unwrapped } from './readFiles'
import { resultFile } from './results'
import { plainEnds, withLineEnds, writeText, type Encoding } from './textFile'

/** One file with the text a model made of it. The file itself is only read. */
export interface Changed {
  name: string
  before: string
  after: string
  /** How a text file keeps its letters. Without it the text comes from a Word or PDF file. */
  encoding?: Encoding
}
export const FORMATS = ['same', 'docx', 'txt', 'md', 'csv', 'json'] as const
/** `same`: a text file stays what it is, the text of a Word or PDF file becomes a Word file. */
export type Format = (typeof FORMATS)[number]

const ending = (name: string) => /\.([^.]+)$/.exec(name)?.[1].toLowerCase()
const isDocument = (name: string) => fileKind(new File([], name)) === 'document'
export const formatOf = (file: Changed, format: Format) => format !== 'same' ? format : isDocument(file.name) ? 'docx' : ending(file.name) ?? 'txt'

/** The text as the model gets it. The lines of a PDF end where the paper does, and a table of a Word file comes as rows only:
 * with the line below its first row it stays a table in the new file. */
export function forModel(name: string, text: string): string {
  if (!isDocument(name)) return plainEnds(text)
  const whole = ending(name) === 'pdf' ? unwrapped(text).split('\n').join('\n\n') : plainEnds(text)
  return whole.replace(/(?:^\| .* \|(?:\n|$)){2,}/gm, table => {
    const rows = table.trimEnd().split('\n'), cells = rows.map(row => row.split(' | ').length), wide = Math.max(...cells)
    if (/^\| ?:?-+/.test(rows[1])) return table
    return [rows[0] + '  |'.repeat(wide - cells[0]), '|' + ' --- |'.repeat(wide), ...rows.slice(1)].join('\n') + (table.endsWith('\n') ? '\n' : '')
  })
}
/** The answer as the text of the file: a text file has no code fence around it and keeps its last line end. */
export const fromModel = (name: string, answer: string, before: string) => isDocument(name) ? answer : fileFromAnswer(answer, before)

/** "Letter.docx" becomes "Letter (changed).docx". `taken`: names that are in use, which this one joins. */
export function changedName(file: Changed, format: Format, taken = new Set<string>()): string {
  const base = t('work.batch.changedName', { name: file.name.replace(/\.[^.]+$/, '') }), end = '.' + formatOf(file, format)
  let name = base + end
  for (let n = 2; taken.has(name.toLowerCase()); n++) name = `${base} ${n}${end}`
  taken.add(name.toLowerCase())
  return name
}

/** The changed text as a file. A text file keeps its line ends and the way its letters are stored; `other`: it could not. */
export async function changedFile(file: Changed, format: Format): Promise<{ data: Blob; other?: boolean }> {
  const end = formatOf(file, format)
  if (end === 'json') {
    try { JSON.parse(file.after) } catch { throw Error(t('work.error.json')) }
  }
  const document = isDocument(file.name)
  // the text of a document has the signs of Markdown for its headings and lists, a text file only its own signs
  if (end === 'docx' || document && end === 'txt')
    return { data: await resultFile(file.after, file.name, end, document ? 'mixed' : ending(file.name) === 'md' ? undefined : 'lines', true) }
  const text = withLineEnds(plainEnds(file.after), file.before), bytes = writeText(text, file.encoding ?? 'utf-8')
  return { data: new Blob([bytes ?? writeText(text, 'utf-8-sig')!], { type: 'text/plain' }), other: !bytes }
}
