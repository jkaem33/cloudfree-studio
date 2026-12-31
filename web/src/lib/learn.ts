/** Quiz, flash cards and a summary from the person's own text: what the model is asked for and how its answer is read. */
import { STEP_CHARS } from './step'

export interface Question {
  question: string
  /** Mixed when it was made; `right` is the place of the right one. */
  options: string[]
  right: number
  why: string
  /** Not known at the first try, the last time it was asked. */
  hard?: boolean
}
export interface Card {
  front: string
  back: string
  hard?: boolean
}
/** What a set asks about, as it stands in the list. */
export const asked = (item: Question | Card) => 'front' in item ? item.front : item.question
/**
 * Where an entry stands now: at its place, or elsewhere if another window moved the entries. Two can ask the same and have
 * different answers, so the whole entry counts, without how well it is known; what it asks decides only when it was changed
 * there. -1: it is gone.
 */
export function placeOf<T extends Question | Card>(items: T[], item: T, at: number) {
  const whole = (entry: T) => JSON.stringify({ ...entry, hard: undefined }), one = whole(item)
  if (items[at] && whole(items[at]) === one) return at
  const same = items.findIndex((entry) => whole(entry) === one)
  return same < 0 ? items.findIndex((entry) => asked(entry) === asked(item)) : same
}
export type LearnKind = 'quiz' | 'cards' | 'summary'
export interface LearnSet {
  id: string
  /** Shown in the list and used to join two browsers' lists (persist.ts). */
  name: string
  kind: LearnKind
  date: string
  questions?: Question[]
  cards?: Card[]
  summary?: string
  /** The last time all of it was practiced: how many were known at the first try. */
  last?: { right: number; count: number; date: string }
}

export const LEARN_KEY = 'studio.learn.v1'
const SETS_MAX = 40
/** Room for the instruction. */
export const LEARN_CHARS = STEP_CHARS - 3000

const text = (value: unknown, max = 1000) => (typeof value === 'string' || typeof value === 'number' ? String(value).trim().slice(0, max) : '')

/**
 * All complete JSON objects in an answer, inner ones before the one around them is given up. Models wrap the
 * JSON in words or a code fence, name the list differently or stop in the middle: every whole entry counts.
 */
function* objects(answer: string): Generator<Record<string, unknown>> {
  for (let at = answer.indexOf('{'); at >= 0; ) {
    let depth = 0, quoted = false, end = -1
    for (let i = at; i < answer.length; i++) {
      const c = answer[i]
      if (quoted) {
        if (c === '\\') i++
        else if (c === '"') quoted = false
      } else if (c === '"') quoted = true
      else if (c === '{') depth++
      else if (c === '}' && --depth === 0) {
        end = i + 1
        break
      }
    }
    let next = at + 1
    if (end > 0) {
      try {
        const value = JSON.parse(answer.slice(at, end)) as Record<string, unknown>
        if (!Object.values(value).some((v) => Array.isArray(v) && v.some((x) => x && typeof x === 'object'))) {
          yield value
          next = end
        }
      } catch {
        /* not JSON as a whole: look inside */
      }
    }
    at = answer.indexOf('{', next)
  }
}

export function readQuestions(answer: string, random: () => number = Math.random): Question[] {
  const out: Question[] = []
  for (const o of objects(answer)) {
    const question = text(o.question), correct = text(o.correct, 300)
    const wrong = [...new Set((Array.isArray(o.wrong) ? o.wrong : []).map((w) => text(w, 300)))].filter((w) => w && w.toLowerCase() !== correct.toLowerCase()).slice(0, 5)
    if (!question || !correct || !wrong.length || out.some((q) => q.question === question)) continue
    const right = Math.floor(random() * (wrong.length + 1))
    out.push({ question, options: [...wrong.slice(0, right), correct, ...wrong.slice(right)], right, why: text(o.why) })
  }
  return out
}

export function readCards(answer: string): Card[] {
  const out: Card[] = []
  for (const o of objects(answer)) {
    const front = text(o.front), back = text(o.back)
    if (front && back && !out.some((c) => c.front === front)) out.push({ front, back })
  }
  return out
}

/** The set as the page can use it, only with the content of its kind; null: it is damaged. */
function usable(saved: LearnSet): LearnSet | null {
  if (typeof saved?.id !== 'string' || typeof saved.name !== 'string') return null
  const { questions, cards, summary, last, ...rest } = saved
  const set = { ...rest, date: text(saved.date), ...(typeof last?.right === 'number' && typeof last.count === 'number' && { last: { ...last, date: text(last.date) } }) }
  if (set.kind === 'summary') return typeof summary === 'string' ? { ...set, summary } : null
  if (set.kind === 'cards')
    return Array.isArray(cards) && cards.length && cards.every((c) => typeof c?.front === 'string' && typeof c.back === 'string') ? { ...set, cards } : null
  return set.kind === 'quiz' && Array.isArray(questions) && questions.length &&
    questions.every((q) => typeof q?.question === 'string' && Array.isArray(q.options) && q.options.every((o) => typeof o === 'string') && typeof q.right === 'number' && q.right in q.options)
    ? { ...set, questions: questions.map((q) => ({ ...q, why: text(q.why) })) } : null
}

export function savedSets(): LearnSet[] {
  try {
    const list = JSON.parse(localStorage.getItem(LEARN_KEY) || '[]') as LearnSet[]
    return list.map(usable).filter((s) => s !== null)
  } catch {
    return []
  }
}

export const setsFull = (sets: LearnSet[]) => sets.length >= SETS_MAX
export function storeSets(sets: LearnSet[]) {
  localStorage.setItem(LEARN_KEY, JSON.stringify(sets))
}

/** A name no other set has: "Lease", "Lease (2)". */
export function freeName(name: string, sets: LearnSet[]): string {
  const base = name.replace(/\s+/g, ' ').trim().slice(0, 54)
  let out = base
  for (let n = 2; sets.some((s) => s.name === out); n++) out = `${base} (${n})`
  return out
}

/** A set to print or to pass on (Markdown): the questions first, what is right on a list of its own below them. */
export function setText({ questions, cards, summary }: LearnSet, t: (key: 'work.learn.solutions' | 'work.learn.field.front' | 'work.learn.field.back') => string): string {
  const letter = (i: number) => String.fromCharCode(65 + i)
  // the page shows these words as they are: in Markdown "5*3*2" would lose its stars and "<b>" would vanish
  const line = (value: string) => value.replace(/\s+/g, ' ').replace(/[`*[<~]|(?<![\p{L}\p{N}])_|_(?![\p{L}\p{N}])/gu, '\\$&')
  if (questions) return [
    ...questions.map((q, n) => `**${n + 1}. ${line(q.question)}**\n\n${q.options.map((option, i) => `- ${letter(i)}: ${line(option)}`).join('\n')}`),
    `## ${t('work.learn.solutions')}`,
    questions.map((q, n) => `${n + 1}. ${letter(q.right)}: ${line(q.options[q.right])}${q.why && `. ${line(q.why)}`}`).join('\n'),
  ].join('\n\n')
  if (cards) return [[t('work.learn.field.front'), t('work.learn.field.back')], ['---', '---'], ...cards.map((c) => [c.front, c.back])]
    .map((row) => `| ${row.map((cell) => line(cell).replaceAll('|', '\\|')).join(' | ')} |`).join('\n')
  return summary ?? ''
}

/** The first line with words names the material when no file did. */
export const titleOf = (material: string) => (material.split('\n').map((l) => l.replace(/^[#>*\-\s]+/, '').trim()).find(Boolean) ?? '').slice(0, 50)
