import { STEP_CHARS } from './step'

/** Text around the passage that the model gets, so that the new words fit in. */
const AROUND = 4000

/** The selection without blank ends and with whole words; an empty one means the whole text. */
export function passageAt(text: string, start: number, end: number): [number, number] {
  if (start > end) [start, end] = [end, start]
  if (!text.slice(start, end).trim()) return [text.length - text.trimStart().length, text.trimEnd().length]
  const letter = /[\p{L}\p{N}]/u
  while (/\s/.test(text[start])) start++
  while (/\s/.test(text[end - 1])) end--
  while (start > 0 && letter.test(text[start - 1]) && letter.test(text[start])) start--
  while (end < text.length && letter.test(text[end - 1]) && letter.test(text[end])) end++
  return [start, end]
}

export const passageFits = (length: number) => length + 2 * AROUND + 100 <= STEP_CHARS

/** The passage marked inside its surroundings. */
export function passageRequest(text: string, start: number, end: number): string {
  return `${text.slice(Math.max(0, start - AROUND), start)}<passage>${text.slice(start, end)}</passage>${text.slice(end, end + AROUND)}`
}

/** "drei" in the text and "3" in the suggestion are the same number. */
const WORDS = ['zero null', 'one ein eins eine einen einem einer eines', 'two zwei', 'three drei', 'four vier', 'five fünf', 'six sechs',
  'seven sieben', 'eight acht', 'nine neun', 'ten zehn', 'eleven elf', 'twelve zwölf']
const NUMBER = new Map(WORDS.flatMap((words, n) => words.split(' ').map((word) => [word, String(n)] as const)))

/** The whole numbers in a text: "1.000" is one, "09:30" and "3.10." are two each. */
const numbersIn = (text: string) =>
  (text.replace(/(\d)[.,'’\u00a0\u202f](?=\d{3}(?!\d))/g, '$1').match(/\d+/g) ?? []).map((n) => n.replace(/^0+(?=\d)/, ''))

/** The numbers and dates of a suggestion that stand nowhere in `known`, as they are written there. The model may have made them up. */
export function newNumbers(suggestion: string, known: string): string[] {
  const have = new Set(['0', ...numbersIn(known), ...(known.toLowerCase().match(/\p{L}+/gu) ?? []).flatMap((word) => NUMBER.get(word) ?? [])])
  let item = 0 // the numbers of a list: 1., 2., 3.
  const text = suggestion.replace(/^[ \t>]*(\d{1,3})(?=[.)][ \t])/gm, (all, n) => (+n === 1 || +n === item + 1 ? ((item = +n), '') : all))
  return [...new Set(text.match(/\d+(?:[.,:/'’\u00a0\u202f-]\d+)*/g) ?? [])].filter((number) => numbersIn(number).some((n) => !have.has(n)))
}

/** "nicht", "kein", "without": a passage with one that comes back without any may say the opposite now, and the other way round. */
const NOT = /(?<!\p{L})(?:nicht|nichts|kein(?:e[mnrs]?)?|nie|niemals|niemand(?:e[mn])?|nirgends|ohne|weder|not|no(?!\.)|never|none|nobody|nothing|without|neither|cannot|\p{L}+n['’]t)(?!\p{L})/iu

/** What became of the negations: the first one of the side that has some, if the other side has none. */
export function turned(before: string, after: string): { gone?: string; added?: string } {
  const [was, is] = [NOT.exec(before)?.[0], NOT.exec(after)?.[0]]
  return was && !is ? { gone: was } : is && !was ? { added: is } : {}
}

/** "sofern", "if", "unless": words that make a condition. Not "auch wenn" and "even if", which mean "although". */
const IF = /(?<!\p{L})(?<!(?:auch|selbst|als|wie|even|as)\s)(?:(?:nur|erst|außer|only|except)\s)?(?:wenn|falls|sofern|soweit|sobald|solange|vorausgesetzt|vorbehaltlich|es sei denn|unter der (?:Voraussetzung|Bedingung)|im Falle?|if|unless|provid(?:ed|ing) that|(?:as|so) long as|on (?:the )?condition|in case|in the event|subject to|assuming)(?!\p{L})/giu
/** What a simpler sentence can say instead: "Wer zahlt, darf …", "Ohne Antrag …", "Bei Regen …", "Sollten Sie …", "Regnet es? Dann …". */
const ELSE = /(?<!\p{L})(?:wer|whoever|anyone who|when|once|whether|ob|sonst|otherwise|ohne|without|beim?|außer(?! wenn)|except(?! if)|(?:nur|erst|only) (?:mit|nach|with|after|by))(?!\p{L})|(?:^|[.!?:;,]\s+)(?:sollten?|should)(?!\p{L})|[?,]\s+(?:dann|then)(?!\p{L})/gimu

/** The conditions of a passage that may be gone: a new version often makes a duty of one ("The landlord must agree."). [] as long as
 * there are as many as before, in whatever words. It can only count them, so it may name one that is still there in other words. */
export function lostConditions(before: string, after: string): string[] {
  const all = (text: string) => [...text.matchAll(IF)].map((found) => {
    const clause = found[0] + /^,?[^.,;:!?\n]{0,80}/.exec(text.slice(found.index + found[0].length, found.index + found[0].length + 100))![0]
    return { word: found[0].toLowerCase().replace(/^(?:nur|erst|außer|only|except)\s/, ''), clause: clause.length > 80 ? clause.slice(0, 80).replace(/\s+\S*$/, ' …') : clause.trim() }
  }).filter(({ clause }) => !/\b(?:Fragen|questions?)\b/i.test(clause)) // "if you have any questions" becomes "with questions"
  const others = (text: string) => text.match(ELSE)?.length ?? 0
  const [was, is] = [all(before), all(after)]
  if (is.length >= was.length || is.length + others(after) >= was.length + others(before)) return []
  const kept = new Set(is.map(({ word }) => word))
  const gone = was.filter(({ word }) => !kept.has(word))
  return [...new Set((gone.length ? gone : was).map(({ clause }) => clause))]
}

/** The answer of the model as a passage: without the marks, and without a code fence the passage did not have. */
export function passageFrom(answer: string, before: string): string {
  let out = answer.trim()
  const marked = /<passage>([\s\S]*?)<\/passage>/i.exec(out)
  out = (marked ? marked[1] : out.replace(/<\/?passage>/gi, '')).trim()
  const fence = /^```(?:markdown|md|text)?\n([\s\S]*?)\n```$/.exec(out)
  if (fence && !before.startsWith('```') && !fence[1].includes('```')) out = fence[1].trim()
  return out
}

/** The corrected passage from an answer that lists the differences first: what stands between the last marks. '' without them. */
export function passageCompared(answer: string, before: string): string {
  const at = answer.toLowerCase().lastIndexOf('<passage>')
  return at < 0 || !/<\/passage>/i.test(answer.slice(at)) ? '' : passageFrom(answer.slice(at), before)
}
