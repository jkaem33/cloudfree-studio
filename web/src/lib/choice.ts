/**
 * A question the model asks with buttons: a code block with the language `choice` (chat_context.py, "context.choice").
 *
 * Models also write it as a `json` block, as a block without a language or as bare JSON. That counts too, but only once,
 * at the very end of an answer, and only with exactly the keys of a question: JSON somebody asked for stays JSON.
 * The exports have the same rules (choices.py); both run the cases in `server/tests/choice_blocks.json`.
 */
export interface Choice {
  question: string
  options: string[]
  /** Several may be picked. */
  multiple: boolean
}

const MOST = 8
/** A longer block is no question. */
const CODE_CHARS = 20_000
/** Of one without the language `choice`. */
const QUESTION_CHARS = 500, OPTION_CHARS = 120, LOOSE_CHARS = 2_000
const KEYS = ['question', 'options', 'multiple']

const text = (v: unknown) => (typeof v === 'string' ? v.trim() : typeof v === 'number' ? String(v) : '')
const chars = (v: string) => Array.from(v).length

function object(code: string): Record<string, unknown> | null {
  try {
    const data: unknown = JSON.parse(code)
    return data && typeof data === 'object' && !Array.isArray(data) ? (data as Record<string, unknown>) : null
  } catch {
    return null
  }
}

/** Also with a closing bracket too many or too few, as models sometimes write it. */
function read(code: string): Record<string, unknown> | null {
  if (code.length > CODE_CHARS) return null
  const whole = object(code)
  if (whole || !code.includes('"options"') || !code.trimEnd().endsWith('}')) return whole
  return object(code.replace(/([\]}])(?:\s*\1)+/g, '$1')) ?? object(code.replace(/[\]}\s]+$/, ']}'))
}

/** null: not a question with at least two answers; the block then stays code. */
export function parseChoice(code: string): Choice | null {
  const data = read(code)
  const options = (Array.isArray(data?.options) ? data.options : [])
    .map((o) => text(o) || text((o as { label?: unknown } | null)?.label)).filter(Boolean)
  const unique = [...new Set(options)].slice(0, MOST)
  const question = text(data?.question)
  return question && unique.length > 1 ? { question, options: unique, multiple: data?.multiple === true } : null
}

/** JSON that is a question and nothing else. */
function exact(code: string): boolean {
  const data = read(code)
  if (!data) return false
  const { question, options, multiple = false } = data
  return Object.keys(data).every((k) => KEYS.includes(k)) && typeof multiple === 'boolean'
    && typeof question === 'string' && chars(question) <= QUESTION_CHARS
    && Array.isArray(options) && options.length <= MOST
    && options.every((o) => typeof o === 'string' && !!o.trim() && chars(o) <= OPTION_CHARS)
    && !!parseChoice(code)
}

/** The code blocks: first line, last line, language. Each line is read once; one without an end takes the rest. */
function blocksOf(lines: string[]): [first: number, end: number, language: string][] {
  const found: [number, number, string][] = []
  let marks = '', language = '', first = 0
  lines.forEach((raw, i) => {
    const line = raw.trim()
    const mark = line[0]
    if (mark !== '`' && mark !== '~') return
    let count = 0
    while (line[count] === mark) count++
    const info = line.slice(count)
    if (marks) {
      if (mark !== marks[0] || count < marks.length || info) return
      found.push([first, i, language])
      marks = ''
    } else if (count > 2 && !(mark === '`' && info.includes('`'))) {
      marks = line.slice(0, count)
      language = info.trim().toLowerCase()
      first = i
    }
  })
  return marks ? [...found, [first, lines.length, language]] : found
}

/** What stands at the end and could be a question without the language `choice`. `open`: a block without its end, or none. */
function looseEnd(lines: string[]): { first: number; code: string; open: boolean } | null {
  let last = lines.length - 1
  while (last > 0 && !lines[last].trim()) last--
  const [start, end, language] = blocksOf(lines).at(-1) ?? [0, -1, '']
  if (end >= last) return language === '' || language === 'json' ? { first: start, code: lines.slice(start + 1, end).join('\n'), open: end === lines.length } : null
  let first = last
  while (first > end && !lines[first].trimStart().startsWith('{')) first--
  return first > end ? { first, code: lines.slice(first, last + 1).join('\n'), open: true } : null
}

const START = '{"question":'

/**
 * The answer with the question at its end as a `choice` block, however the model wrote it down. `live`: more text may
 * come. Then a block that begins like a question waits, so that its JSON does not flash up before the buttons.
 */
export function settleChoice(content: string, live = false): string {
  if (!live && !content.includes('"options"')) return content
  const lines = content.split('\n')
  const found = looseEnd(lines)
  if (!found || found.code.length > CODE_CHARS) return content
  const above = lines.slice(0, found.first).join('\n')
  if (above.includes('"options"')) return content
  const block = `${above ? `${above}\n` : ''}\`\`\`choice\n`
  const end = found.code.lastIndexOf('}') + 1
  const json = found.code.slice(0, end), rest = found.code.slice(end).trim()
  if (exact(json) && (!rest || (live && /^(`{1,2}|~{1,2})$/.test(rest)))) return `${block}${json}\n\`\`\``
  if (!live || !found.open || found.code.length > LOOSE_CHARS || read(json)) return content
  const begin = found.code.trimStart().slice(0, 40).replace(/\s/g, '')
  if (begin.startsWith(START)) return block + found.code
  return START.startsWith(begin) ? above : content
}

/** The same as text, for copies, files and the voice: the question and its answers as a list. `answer`: written by the model, not by the person. */
export function plainChoices(content: string, answer = true): string {
  if (!content.includes('"options"')) return content
  const lines = (answer ? settleChoice(content) : content).split('\n')
  const out: string[] = []
  let done = 0
  for (const [first, end, language] of blocksOf(lines)) {
    const c = language === 'choice' ? parseChoice(lines.slice(first + 1, end).join('\n')) : null
    if (!c) continue
    out.push(...lines.slice(done, first), `**${c.question}**\n\n${c.options.map((o) => `- ${o}`).join('\n')}`)
    done = end + 1
  }
  return done ? [...out, ...lines.slice(done)].join('\n') : content
}

/** The text ends with a question that waits for a click. */
export const asksChoice = (content: string) => plainChoices(content) !== content
