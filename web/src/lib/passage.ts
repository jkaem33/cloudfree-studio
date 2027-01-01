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

/** Words with a "not" inside: "unless you pay" and "if you do not pay" are the same. */
const INNER = /(?<!\p{L})(?:unless|except|refus|declin|fail|lack|absen|prohibit|forbid|außer(?!dem|halb|gewöhnlich|ordentlich)|es sei denn|verbot|untersag|unzulässig|ausgeschlossen|verweiger|abgelehnt|lehnt|fehl(?:t|en)|unterbleib|unterlässt|unterlassen|entfällt|entfallen)/iu
const ONLY = /(?<!\p{L})(?:only|until|nur|erst|lediglich|ausschließlich)(?!\p{L})/iu

/** What became of the negations: the first one of the side that has some, if the other side has none, in whatever words. */
export function turned(before: string, after: string): { gone?: string; added?: string } {
  const [was, is] = [NOT.exec(before)?.[0], NOT.exec(after)?.[0]]
  if (was && !is) return INNER.test(after) ? {} : { gone: was }
  return is && !was && !INNER.test(before) && !ONLY.test(before) ? { added: is } : {}
}

/** "sofern", "if", "unless": words that make a condition. Not "auch wenn" and "even if", which mean "although". */
const IF = /(?<!\p{L})(?<!(?:auch|selbst|als|wie|even|as)\s)(?:(?:nur|erst|außer|only|except)\s)?(?:wenn|falls|sofern|soweit|sobald|solange|vorausgesetzt|vorbehaltlich|es sei denn|unter der (?:Voraussetzung|Bedingung)|im Falle?|if|unless|provid(?:ed|ing) that|(?:as|so) long as|on (?:the )?condition|in case|in the event|subject to|assuming)(?!\p{L})/giu
const CONDITION = new RegExp(IF.source, 'iu')
/** What a simpler sentence can say instead: "Wer zahlt, darf …", "Ohne Antrag …", "Bei Regen …", "Sollten Sie …", "Regnet es? Dann …",
 * "Ist er gut, erhöhen wir …". */
const ELSE = /(?<!\p{L})(?:wer|whoever|anyone who|when|once|whether|ob|sonst|otherwise|ohne|without|beim?|außer(?! wenn)|except(?! if)|(?:nur|erst|only) (?:mit|nach|with|after|by))(?!\p{L})|(?:^|[.!?:;,]\s+)(?:sollten?|should)(?!\p{L})|[?,]\s+(?:dann|then)(?!\p{L})|(?<=^|[.!?:;]\s+)(?:ist|sind|hat|haben|wird|werden|kann|können|will|wollen|muss|müssen|darf|dürfen|liegt|liegen|fehlt|fehlen|gibt|kommt|kommen|geht|tritt|zahlt|zahlen|stimmt|stimmen|bleibt|bleiben)(?!\p{L})(?=[^.!?\n]{1,200},[^.!?\n]{1,200}(?:[.;!\n]|$))/gimu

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

/** Where a sentence ends, roughly: "Dr. Weiß" is two. */
const SENTENCE = /(?<=[.!?][)"”“»’]?)\s+(?=[("„“«‚‘]?\p{Lu})/u
/** "Das gilt nur, wenn …", "This is only if …", but not "Das gilt auch, wenn …" */
const POINTS = /^(?:das|dies|this|that)\s+(?:gilt|geht|ist|darf|dürfen|kann|können|muss|müssen|passiert|geschieht|macht|tut|applies|is|may|can|must|happens|works|holds|only)(?!\p{L})/iu
/** "Oder wenn …", "Unless you told us." */
const BARE = /^(?:(?:und|oder|aber|jedoch|and|or|but)\s+)?(?:(?:nur|erst|außer|only|except)[\s,]+)?(?:wenn|falls|sofern|soweit|solange|es sei denn|if|unless|provid(?:ed|ing) that)(?!\p{L})/iu

/** Conditions of a new version that stand in a sentence of their own, each with the sentence before it: after a "not" they say the
 * opposite ("We tell nobody. This is only if you agree."). Not those that stood alone in the passage already. */
export function looseConditions(before: string, after: string): { text: string; words: string; turned: boolean }[] {
  const found: { text: string; words: string; turned: boolean }[] = []
  for (const paragraph of after.split(/\n+/)) {
    /** What a condition after it may belong to: a sentence, with those that point back to it ("Das passiert sofort."). */
    let [lead, open] = ['', false]
    for (const sentence of paragraph.split(SENTENCE)) {
      const bare = BARE.exec(sentence)
      // "If it rains we stay": in English the comma may be missing
      const loose = lead && !before.includes(sentence) && (bare
        ? /es sei denn/i.test(bare[0]) || !sentence.includes(',') && !/^if/i.test(sentence)
        : POINTS.test(sentence) && !/(?<!\p{L})(?:auch|even|also)(?!\p{L})/iu.test(sentence) && CONDITION.test(sentence))
      if (loose && open) found.at(-1)!.text += ` ${sentence}`
      else if (loose) found.push({ text: `${lead} ${sentence}`, words: sentence, turned: NOT.test(lead) })
      else lead = lead && POINTS.test(sentence) ? `${lead} ${sentence}` : sentence
      open = !!loose
    }
  }
  return found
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

/** A new version with the corrections of the model: it quotes each wrong place between <wrong> marks and writes it anew between
 * <right> marks, or answers <none/>. null: nothing of that, or a place that is not in the text, so nobody knows whether it is right. */
export function corrected(text: string, answer: string): string | null {
  const fixes = [...answer.matchAll(/<wrong>([\s\S]*?)<\/wrong>\s*<right>([\s\S]*?)<\/right>/gi)].map(([, wrong, right]) => [wrong.trim(), right.trim()])
    .sort(([a], [b]) => b.length - a.length) // one place inside another is done with the larger one
  if (!fixes.length) return /<none\s*\/?>/i.test(answer) ? text : null
  const quoted = (words: string) => new RegExp(words.split(/\s+/).map((word) => word.replace(/[\\^$.*+?()[\]{}|]/g, '\\$&')
    .replace(/["„“”«»]/g, '["„“”«»]').replace(/['’‘‚]/g, "['’‘‚]")).join('\\s+'), 'u')
  let out = text
  for (const [wrong, right] of fixes) {
    const place = [wrong, wrong.replace(/^["„“”«»]+|["„“”«»]+$/g, '')].filter(Boolean).map(quoted).find((words) => words.test(text))
    if (!place) return null
    out = out.replace(place, (_, at: number) => {
      const next = out[at + _.length]
      return next && /[.!?]/.test(next) && right.endsWith(next) ? right.slice(0, -1) : right
    })
  }
  return out.replace(/[ \t]{2,}(?=\S)/g, (gap, at: number) => (at && out[at - 1] !== '\n' ? ' ' : gap)).trim()
}
