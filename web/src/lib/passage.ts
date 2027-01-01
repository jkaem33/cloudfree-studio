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
const NOT = /(?<!\p{L})(?<!(?:zögern Sie|zöger|hesitate to) )(?:nicht|nichts|kein(?:e[mnrs]?)?|nie|niemals|niemand(?:e[mn])?|nirgends|ohne|weder|not(?! hesitate)|no(?!\.)|never|none|nobody|nothing|without|neither|cannot|\p{L}+n['’]t(?! hesitate))(?!\p{L})/iu

/** Words with a "not" inside: "unless you pay" and "if you do not pay" are the same. */
const INNER = /(?<!\p{L})(?:unless|except|refus|refrain|avoid|declin|fail|lack|absen|prohibit|forbid|ban(?:s|ned)?(?!\p{L})|void(?!\p{L})|invalid|overdue|undamaged|free of charge|for free(?!\p{L})|außer(?!dem|halb|gewöhnlich|ordentlich)|es sei denn|verbot|untersag|unzulässig|unwirksam|ungültig|unvollständig|rechtswidrig|mangels|(?:kosten|gebühren)(?:los|frei)|unentgeltlich|ausgeschlossen|verweiger|abgelehnt|lehnt|fehl(?:t|en)|unterbleib|unterlässt|unterlassen|entfällt|entfallen|erlischt)|(?<!\p{L})nicht(?!s(?!\p{L}))\p{L}/giu
const ONLY = /(?<!\p{L})(?:only|until|nur|erst|lediglich|ausschließlich)(?!\p{L})/giu
const count = (text: string, words: RegExp) => text.match(words)?.length ?? 0

/** What became of the negations: the first one of the side that has some, if the other side has none and says it in no other word. */
export function turned(before: string, after: string): { gone?: string; added?: string } {
  // "nicht nur A, sondern auch B" is "A und B", but not "nur A"
  const both = (text: string, other: string) => (/(?<!\p{L})(?<!(?:nicht|not) )(?:nur|only)(?!\p{L})/iu.test(other) ? text : text.replace(/(?<!\p{L})(?:nicht nur|not only)(?!\p{L})/giu, ' '))
  const [was, is] = [NOT.exec(both(before, after))?.[0], NOT.exec(both(after, before))?.[0]]
  const more = (one: string, other: string, words: RegExp) => count(one, words) > count(other, words)
  // "no refund unless it is cancelled" is "a refund only if it is cancelled"
  if (was && !is) return more(after, before, INNER) || (count(before, INNER) && more(after, before, ONLY)) ? {} : { gone: was }
  return is && !was && !more(before, after, INNER) && !more(before, after, ONLY) ? { added: is } : {}
}

/** Where a sentence ends, roughly: "Dr. Weiß" is two. */
const SENTENCE = /(?<=[.!?][)"”“»’]?)\s+(?=[("„“«‚‘]?\p{Lu})|\n+/u
interface Sentence { text: string; start: number; end: number }
function sentencesOf(text: string): Sentence[] {
  const all: Sentence[] = []
  let start = 0
  for (const part of text.split(SENTENCE)) {
    start = text.indexOf(part, start)
    if (part.trim()) all.push({ text: part, start, end: start + part.length })
    start += part.length
  }
  return all
}

/** The words of a sentence that say what it is about, without endings that only the grammar needs. */
const SMALL = new Set(`aber alle allem allen aller alles auch beim bereits dabei dafür damit dann darf deren dessen diese diesem diesen dieser dieses doch dort durch dürfen
  eine einem einen einer eines etwas falls gegen gilt habe haben hatte hierfür hätte ihnen ihre ihrem ihren ihrer ihres immer innerhalb jede jedem jeden jeder jedes jedoch kann keine
  keinem keinen keiner kommt könnte können mehr muss müssen nach nicht noch nur oder ohne schon sein seine seinem seinen seiner seit sich sind sobald sofern solange soll sollte sollten
  sowie soweit über unter vom voraussetzung bedingung wann weil welche wenn werden wird worden wurde wurden zwischen
  about after also although been before being both case condition could does done each even event from have having into less long more most must once only other ours over provided
  providing shall should since some such than that their them then there these they this those though unless under until upon were what when where whether which while will with
  within without would your yours`.split(/\s+/))
const topics = (text: string) => [...new Set((text.toLowerCase().match(/\p{L}{4,}/gu) ?? []).filter((word) => !SMALL.has(word))
  .map((word) => word.replace(/ä/g, 'a').replace(/ö/g, 'o').replace(/ü/g, 'u')))]
/** "zugestimmt" and "zustimmen", but not "Mieter" and "Vermieter". */
function alike(a: string, b: string): boolean {
  if (a === b) return true
  if (a.length > b.length) [a, b] = [b, a]
  if (/^ver/.test(b) !== /^ver/.test(a) && b.endsWith(a)) return false
  for (let size = a.length; size >= Math.max(4, a.length / 2); size--)
    for (let at = 0; at + size <= a.length; at++) {
      const found = b.indexOf(a.slice(at, at + size))
      if (found >= 0) return size >= 5 || (size >= 0.8 * a.length && (!at || !found))
    }
  return false
}
const shared = (words: string[], others: string[]) => words.filter((word) => others.some((other) => alike(word, other))).length
/** Longer passages are only counted: there are too many words to compare. */
const COMPARED = 8000

/** "sofern", "if", "unless": words that make a condition. Not "auch wenn" and "even if", which mean "although", and not "Ihres Falls". */
const IF = /(?<!\p{L})(?<!(?:auch|selbst|als|wie|even|as|des|eines|dieses|ihres|meines|(?:schön|dankbar|freuen|appreciate it|grateful),?)\s)(?:(?:nur|erst|außer|only|except)\s)?(?:wenn|falls|sofern|soweit|sobald|solange|vorausgesetzt|vorbehaltlich|es sei denn|unter der (?:Voraussetzung|Bedingung)|im Falle?|if|unless|provid(?:ed|ing) that|(?<!(?:we|I|they|he|she|you|have|has|had|been|be|is|are|was|were|also|and|or|who|that|which|information|services)\s)provided (?:you|we|they|the)(?! with(?!\p{L}))|(?:as|so) long as|on (?:the )?condition|in case|in the event|to the extent that|subject to|assuming)(?!\p{L})/giu
const CONDITION = new RegExp(IF.source, 'iu')
/** Conditions in other words: "Sollten Sie …", "Bei Verzug …", "nur mit Zustimmung". */
const AS_IF = /(?<=^|[.!?]\s{1,3})(?:(?:sollten?|should)(?=\s[^.!?\n]{1,200},)|bei(?= (?:nicht|\p{L}*(?:verzug|versto|verlust|verspätung|krankheit|bedarf|verdacht|zweifel|schäden))\p{L}*))|(?<!\p{L})(?:nur|erst|only) (?:mit|nach|with|after)(?!\p{L})/gimu
/** What a simpler sentence can say instead: "Wer zahlt, darf …", "Ohne Antrag …", "Bei Regen …", "Sollten Sie …", "Regnet es? Dann …",
 * "Ist er gut, erhöhen wir …", "nur so viel, wie nötig", "Vor der Zahlung … nicht". */
const ELSE = /(?<!\p{L})(?:wer|whoever|anyone who|(?<!(?<!\p{L})(?:tells?|told|knows?|ask|see|say|show|decide|inform|remember)(?!\p{L})[^.!?\n]{0,40})(?:when|once)|whether|ob|sonst|otherwise|ohne|without|beim?(?=\s\p{L})(?!\s(?:uns|ihnen|mir|dir|euch|ihm|ihr|ihrer|ihrem|der|dem)(?!\p{L}))|außer(?! wenn)|except(?! if)|(?:nur|erst|only) (?:mit|nach|with|after|by)|so viele?[nrs]?(?!\p{L})[^.!?\n]{0,80}\swie|(?:be)?vor(?!\p{L})[^.!?\n]{1,80}\s(?:nicht|keine?[mnrs]?)|before(?!\p{L})[^.!?\n]{1,80}\s(?:not|no)|(?:nicht|not) (?:vor|bevor|before)|nur das, was|only what|as (?:much|many|far) as|only as (?:much|many|far))(?!\p{L})|(?<=^|[.!?:;,]\s{1,3})(?:sollten?|should)(?!\p{L})|[?,]\s+(?:dann|then)(?!\p{L})|(?<=^|[.!?:;]\s{1,3})(?:\p{L}+(?:t|en)|ist|sind|hat|wird|muss|darf) (?:es|er|sie|der|die|das|dem|den|eine?r?|ihre?|man|wir|du|alles|nichts|etwas)(?!\p{L})(?:[^.!?\n]{0,200}\?|[^.!?\n]{0,200}, (?!sonst|bitte)\p{Ll}+ (?=(?:sie|wir|der|die|das|den|eine?|ihre?|er|es|man)(?!\p{L})))|(?<=^|[.!?]\s{1,3})(?:are|is|do|does|have|has|did|can|will) [^.!?\n]{1,200}\?/gimu

interface Clause { word: string; clause: string }
function clausesOf(text: string, words: RegExp): Clause[] {
  return [...text.matchAll(words)].map((found) => {
    const clause = found[0] + /^,?(?:[^.,;:!?\n]|(?<=\d)[.,:](?=\d)|(?<=\d)\.(?=\s?(?:Jan|Feb|Mär|Apr|Mai|Jun|Jul|Aug|Sep|Okt|Nov|Dez))){0,80}/.exec(text.slice(found.index + found[0].length, found.index + found[0].length + 100))![0]
    return { word: found[0].toLowerCase().replace(/^(?:nur|erst|außer|only|except)\s/, ''), clause: clause.length > 80 ? clause.slice(0, 80).replace(/\s+\S*$/, ' …') : clause.trim() }
  }).filter(({ clause }) => !/(?<!\p{L})(?:(?:Rück|An|Nach)?fragen|questions?|weitere Informationen|(?:further|more) information)(?!\p{L})/iu.test(clause)) // "if you have any questions" becomes "with questions"
}

/** The conditions of a passage that may be gone: a new version often makes a duty of one ("The landlord must agree."). One whose words
 * stand in a sentence without a condition is gone, one whose words stand in a conditional sentence is there. For the others, and in a
 * long passage, it counts: there should be as many as before, in whatever words. */
export function lostConditions(before: string, after: string): string[] {
  const [was, is] = [clausesOf(before, IF), clausesOf(after, IF)]
  const [wasToo, isToo] = [clausesOf(before, AS_IF), clausesOf(after, AS_IF)]
  const gone: string[] = []
  const kept = new Set<Clause>()
  if (before.length + after.length < COMPARED) {
    const all = sentencesOf(after)
    const sentences = all.map(({ text }, i) => ({ words: topics(text), open: CONDITION.test(text) || count(text, ELSE) > 0 || (/^(?:dann|then)(?!\p{L})/iu.test(all[i + 1]?.text ?? '') && !MUST.test(text)) }))
    for (const clause of [...was, ...wasToo]) {
      const words = topics(clause.clause)
      const enough = words.length > 2 ? 2 : 1
      const most = (open: boolean) => Math.max(0, ...sentences.filter((sentence) => sentence.open === open).map((sentence) => shared(words, sentence.words)))
      const [there, apart] = [most(true), most(false)]
      if (apart >= enough && apart > there) gone.push(clause.clause)
      else if (there >= enough) kept.add(clause)
    }
  }
  // "erst nach der Zahlung" becomes "vor der Zahlung nicht"
  const counted = (clauses: Clause[]) => clauses.filter(({ word }) => !/nach$|after$/.test(word))
  const [old, now] = [[...was, ...counted(wasToo)], [...is, ...counted(isToo)]]
  if (now.length < old.length && is.length + count(after, ELSE) < was.length + count(before, ELSE)) {
    const words = new Set(now.map(({ word }) => word))
    const open = old.filter((clause) => !kept.has(clause))
    const other = open.filter(({ word }) => !words.has(word))
    if (!gone.length) gone.push(...(other.length ? other : open).map(({ clause }) => clause))
  }
  return [...new Set(gone)]
}

const MAY = /(?<!\p{L})(?:darf|dürfen|kann|können|berechtigt|erlaubt|gestattet|(?<!(?:in|of|by|until|till|before|after|since|from|on|early|late|\d|st|nd|rd|th) )may(?! \d)|can|allowed|entitled|permitted)(?!\p{L})/iu
const MUST = /(?<!\p{L})(?:muss|müssen|verpflichtet|must|shall|(?:have|has|need|needs) to|required|obliged|(?:hat|haben|ist|sind)\s(?![^.!?\n]{0,60}(?:berechtigt|erlaubt|gestattet|möglich|Recht(?!\p{L})))[^.!?\n]{0,120}?(?:(?<!\p{L})zu \p{Ll}+|\p{Ll}{2,}zu\p{Ll}+)e?n)(?!\p{L})/iu

/** "darf nicht", "may not", "must not" forbid, "muss nicht", "need not" leave it open. */
const NO_MAY = /(?<!\p{L})(?:(?:darf|dürfen|kann|können)(?!\p{L})[^.,;:!?\n]*?(?<!\p{L})(?:nicht(?! nur)|kein\p{L}*|nie|niemand\p{L}*)|(?:may|must|shall|can) not|cannot|(?:must|can)n['’]t|not (?:be )?(?:allowed|permitted|entitled)|nicht (?:berechtigt|erlaubt|gestattet))(?!\p{L})/iu
const NO_MUST = /(?<!\p{L})(?:(?:muss|müssen)(?!\p{L})[^.,;:!?\n]*?(?<!\p{L})(?:nicht(?! nur)|kein\p{L}*)|need not|needn['’]t|(?:not|n['’]t) (?:have|need) to|not (?:be )?(?:required|obliged)|nicht verpflichtet)(?!\p{L})/iu
/** What a sentence says somebody may or must do. undefined: nothing, or more than one thing. */
function duty(text: string): 'may' | 'must' | 'no' | 'free' | undefined {
  const rest = text.replace(NO_MAY, ' ').replace(NO_MUST, ' ')
  const all = ([['no', NO_MAY.test(text)], ['free', NO_MUST.test(text)], ['may', MAY.test(rest)], ['must', MUST.test(rest)]] as const).filter(([, there]) => there)
  return all.length === 1 ? all[0][0] : undefined
}

/** Sentences of a new version that say "must" where the passage said "may", or the other way round. Not if another sentence still says
 * "may": "You may remove it once you have told the owner" can become "You may remove it. You must tell the owner first." Nor between "may" and "may not": `turned` looks for the negations. */
export function otherDuties(before: string, after: string): string[] {
  if (before.length + after.length >= COMPARED) return []
  const was = sentencesOf(before).map(({ text }) => ({ duty: duty(text), words: topics(text) }))
  const now = sentencesOf(after).map(({ text }) => {
    const words = topics(text)
    const best = Math.max(...was.map((sentence) => shared(words, sentence.words)))
    return { text, duty: duty(text), from: best && best >= Math.min(2, words.length) ? was.filter((sentence) => shared(words, sentence.words) === best) : [] }
  })
  return now.filter(({ duty: is, from }) => is && from.length && from.every((sentence) => sentence.duty && sentence.duty !== is && !/^(?:no,may|may,no)$/.test(`${is},${sentence.duty}`)
    && !now.some((other) => other.duty === sentence.duty && other.from.includes(sentence)))).map(({ text }) => text)
}

/** Small words that limit a promise, each with what can stand for it, and where it counts. "soweit" is more than "wenn" where it is about
 * an amount, and a "written approval" is more than an approval. */
const LIMITS: [word: RegExp, same: RegExp, where?: RegExp][] = [
  [/(?<!\p{L})(?:soweit(?! ich| wir| bekannt)|in dem Umfang|to the extent|insofar as|(?:so|as) far as(?! I | we | is known))(?!\p{L})/iu, /soweit|so ?viel|so ?weit|nur das, was|umfang|höchstens|extent|as far as|so far as|insofar|only what|as much as|at most|no more than/iu,
    /(?<!\p{L})(?:teil(?:e|s|weise)?|betr[aä]g|kosten|höhe|haft|ersetz|erstatt|zahl|kürz|part|amount|costs?|liab|pay|paid|reimburs|refund|deduct)|[€$£]|(?<!\p{L})Euro(?!\p{L})/iu],
  [/(?<!\p{L})(?:schriftlich\p{L}*|in writing|written)(?!\p{L})/iu, /schrift|schreib|brief|e-?mail|papier|writ|letter/iu],
  [/(?<!\p{L})(?:mindestens|wenigstens|at least|not? less than)(?!\p{L})/iu, /mindest|wenigst|oder (?:mehr|älter)|nicht (?:weniger|unter)|(?<!\p{L})ab(?!\p{L})|at least|or (?:more|older)|minimum|not? less|from/iu],
  [/(?<!\p{L})(?:höchstens|maximal|nicht mehr als|bis zu|at most|up to|not? more than|not exceed\p{L}*)(?!\p{L})/iu, /höchst|maxim|nicht (?:\p{L}+ )?(?:mehr|über|länger)|bis zu|at most|up to|not? (?:\p{L}+ )?(?:more|longer)|maximum|exceed|the most/iu],
  [/(?<!\p{L})(?:im Voraus|vorher(?:ige[mnrs]?)?|zuvor|in advance|beforehand|prior)(?!\p{L})/iu, /(?<!\p{L})(?:vor|vorher|zuvor|bevor|zuerst|erst|voraus|first|before|beforehand|advance|prior|ahead)(?!\p{L})|(?<!\p{L})(?:wenn|nur|if|unless|only)(?!\p{L})[^.!?\n]* (?:hat|haben|has|have)(?!\p{L})/iu],
  [/(?<!\p{L})(?:außer(?= (?:de[nmr]|Ihnen|uns)(?!\p{L}))|apart from|except for)(?!\p{L})/iu, /(?<!\p{L})(?:außer|neben|auch|selbst|sowie|abgesehen|ausgenommen|except|apart|besides|also|too|other)(?!\p{L})/iu],
]

/** Such words of a passage that nothing in the new version stands for, each with its sentence. */
export const lostLimits = (before: string, after: string): { word: string; text: string }[] =>
  LIMITS.flatMap(([word, same, where]) => {
    const text = same.test(after) ? undefined : sentencesOf(before).find((sentence) => word.test(sentence.text) && (!where || where.test(sentence.text)))?.text
    return text ? [{ word: word.exec(text)![0], text }] : []
  })

/** "Das gilt nur, wenn …", "This is only if …", but not "Das gilt auch, wenn …" */
const POINTS = /^(?:es gilt|it (?:only )?applies|it is only)(?!\p{L})|^(?:das|dies|this|that)\s+(?:gilt|geht|ist|darf|dürfen|kann|können|muss|müssen|passiert|geschieht|macht|machen|tut|tun|applies|is|may|can|must|happens|works|holds|only)(?!\p{L})|^(?:we|you|they)\s+(?:may\s+|can\s+|must\s+)?(?:only\s+)?do\s+(?:this|that|so)(?!\p{L})/iu
/** "Das dürfen Sie nur, wenn …" behind a ban says it right. */
const RIGHT = /^(?:das|dies|this|that|you|they)\s+(?:(?:darf|dürfen|geht|kann|können|may|can)(?!\p{L}).{0,40}?(?<!\p{L})(?:nur|erst|only)|(?:ist|is)(?!\p{L}).{0,40}?(?<!\p{L})(?:erlaubt|möglich|allowed|permitted|possible))(?!\p{L})/iu
/** "Oder wenn …", "Unless you told us." */
const BARE = /^(?:(?:und|oder|aber|jedoch|and|or|but)\s+)?(?:(?:nur|erst|außer|only|except)[\s,]+)?(?:wenn|falls|sofern|soweit|solange|es sei denn|if|unless|provid(?:ed|ing) that)(?!\p{L})/iu

export interface Loose { start: number; end: number; text: string; words: string; turned: boolean }

/** Conditions of a new version that stand in a sentence of their own, each with the sentence before it: after a "not" they say the
 * opposite ("We tell nobody. This is only if you agree."). Not those that stood alone in the passage already. */
export function looseConditions(before: string, after: string): Loose[] {
  const found: Loose[] = []
  /** What a condition after it may belong to: a sentence, with those that point back to it ("Das passiert sofort."). */
  let [lead, open] = [null as Sentence | null, false]
  for (const sentence of sentencesOf(after)) {
    const { text, end } = sentence
    if (/^\s*(?:[-*+•#>]|\d+[.)]\s)/.test(text)) lead = null // another entry of a list
    const bare = BARE.exec(text)
    const points = POINTS.test(text)
    // "If it rains we stay": in English the comma may be missing
    const loose = lead && !before.includes(text) && (bare
      ? /es sei denn/i.test(bare[0]) || (!text.slice(bare[0].length).includes(',') && !/^if/i.test(text))
      : points && !/(?<!\p{L})(?:auch|even|also)(?!\p{L})/iu.test(text) && (CONDITION.test(text) || /(?<!\p{L})only when(?!\p{L})/iu.test(text))
        && !(NOT.test(lead.text) && RIGHT.test(text)))
    if (loose && open) {
      const last = found.at(-1)!
      last.end = end
      last.text = after.slice(last.start, end)
    } else if (loose) found.push({ start: lead!.start, end, text: after.slice(lead!.start, end), words: text,
      // "We tell nobody. This does not apply if you agree" is right, if not pretty
      turned: NOT.test(lead!.text) && !NOT.test(text.slice(0, CONDITION.exec(text)?.index ?? 0)) })
    else lead = lead && points ? { start: lead.start, end, text: after.slice(lead.start, end) } : sentence
    open = !!loose
  }
  return found
}

/** A new version in which each of these places is one sentence: the model wrote it between <1> and </1>. A place without a sentence,
 * or with one that has no condition, stays as it is. */
export function rejoined(text: string, places: Loose[], answer: string): string {
  let out = text
  for (const [i, place] of [...places.entries()].reverse()) {
    const sentence = new RegExp(`<${i + 1}>([\\s\\S]*?)</${i + 1}>`).exec(answer)?.[1].trim() ?? ''
    if (!sentence || sentence.includes('\n') || sentence.length > 2 * place.text.length + 40 || !(CONDITION.test(sentence) || count(sentence, ELSE)) || looseConditions('', sentence).length) continue
    out = out.slice(0, place.start) + sentence + out.slice(place.end)
  }
  return out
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

const wordsOf = (text: string) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []

/** One to four sentences of the text that say nearly the same as a quote, if there is only one such place: a model leaves out a "the". */
function nearly(text: string, quote: string): { start: number; text: string } | null {
  const wanted = wordsOf(quote)
  if (wanted.length < 4) return null
  const all = sentencesOf(text)
  const places = all.flatMap(({ start }, i) => [1, 2, 3, 4].filter((n) => i + n <= all.length).map((n) => {
    const place = text.slice(start, all[i + n - 1].end)
    const words = wordsOf(place)
    // the longest row of words that both have
    let row = new Array<number>(wanted.length + 1).fill(0)
    for (const word of words) row = row.reduce<number[]>((next, up, j) => [...next, j === 0 ? 0 : wanted[j - 1] === word ? row[j - 1] + 1 : Math.max(up, next[j - 1])], [])
    return { start, text: place, same: row[wanted.length] / Math.max(words.length, wanted.length) }
  })).sort((a, b) => b.same - a.same)
  return places.length && places[0].same >= 0.8 && (places[1]?.same ?? 0) < places[0].same ? places[0] : null
}

/** A new version with the corrections of the model: it quotes each wrong place between <wrong> marks and writes it anew between
 * <right> marks, or answers <none/>. null: nothing of that, or a place that is not in the text or there more than once, or two that
 * overlap, so nobody knows whether it is right. */
export function corrected(text: string, answer: string): string | null {
  const fixes = [...answer.matchAll(/<wrong>([\s\S]*?)<\/wrong>\s*<right>([\s\S]*?)<\/right>/gi)].map(([, wrong, right]) => [wrong.trim(), right.replace(/<\/?(?:none|old|new|right|wrong)\s*\/?>/gi, '').trim()])
    .filter(([wrong, right]) => wrong !== right)
  if (!fixes.length) return /<none\s*\/?>|<wrong>/i.test(answer) ? text : null
  // it found every line the same and still gives the whole passage back: that corrects nothing
  const lines = [...answer.matchAll(/\|[ \t]*(?:(same|gleich)|different|anders)[ \t.]*$/gim)]
  if (fixes.length === 1 && lines.length && lines.every(([, same]) => same) && sentencesOf(text).length > 2 && wordsOf(fixes[0][0]).join() === wordsOf(text).join()) return text
  const quoted = (words: string) => new RegExp((/^[\p{L}\p{N}]/u.test(words) ? '(?<![\\p{L}\\p{N}])(?<!\\d[.,])' : '') + words.split(/\s+/).map((word) => word.replace(/[\\^$.*+?()[\]{}|]/g, '\\$&')
    .replace(/["„“”«»]/g, '["„“”«»]').replace(/['’‘‚]/g, "['’‘‚]")).join('\\s+') + (/[\p{L}\p{N}]$/u.test(words) ? '(?![\\p{L}\\p{N}]|[.,]\\d)' : ''), 'gu')
  const bare = (words: string) => words.replace(/^["„“”«»]+|["„“”«»]+$/g, '')
  const places: { start: number; end: number; right: string; joins: boolean }[] = []
  for (const [i, [wrong, right]] of fixes.entries()) {
    const exact = [...text.matchAll(quoted(wrong))], marked = !exact.length && bare(wrong)
    const found = marked ? [...text.matchAll(quoted(marked))] : exact
    // as often as it is quoted, one after the other
    const same = fixes.flatMap(([other], at) => (other === wrong ? [at] : []))
    // the quote can also be from the passage: then the place is the one that says nearly what it should say
    const near = found.length ? null : nearly(text, wrong) ?? nearly(text, right)
    if (!near && (!found.length || found.length !== same.length)) return null
    const place = near ?? { start: found[same.indexOf(i)].index, text: found[same.indexOf(i)][0] }
    let [start, end, words] = [place.start, place.start + place.text.length, marked && !near ? bare(right) : right]
    // "unless you agree." for a whole sentence belongs to the one before it
    const joins = /^\p{Lu}[\s\S]*[.!]$/u.test(place.text) && (/^(?:unless|except|but only|es sei denn|außer|aber nur|jedoch nur)(?!\p{L})/u.test(words) || /^(?:(?:only|nur) )?(?:if|provided|as long as|wenn|falls|sofern|soweit|solange)(?!\p{L})[^,]*$/u.test(words))
    if (!joins && /^\p{Lu}/u.test(place.text) && /^\p{Ll}/u.test(words)) words = words[0].toUpperCase() + words.slice(1)
    if (/[,;]$/.test(words) && /[.!?]$/.test(place.text)) words = words.slice(0, -1) + '.'
    const next = /^[.!?:;,]/.exec(text.slice(end))
    if (!words) {
      // nothing stays of it: neither its full stop nor an empty line or an entry of a list without words
      const first = !start || /(?:[.!?:]["“”»)]*\s+|\n[ \t>]*(?:(?:[-*+•]|\d+[.)])[ \t]+)?)$/.test(text.slice(0, start))
      if (next && first) end++
      const line = [text.lastIndexOf('\n', start - 1) + 1, text.indexOf('\n', end) < 0 ? text.length : text.indexOf('\n', end)]
      if (!/[\p{L}\p{N}]/u.test(text.slice(line[0], start).replace(/^\s*\d+[.)]/, '') + text.slice(end, line[1]))) [start, end] = [line[0], Math.min(text.length, line[1] + 1)]
    } else if (next && /[.!?:;,]$/.test(words) && !/[.!?:;,]$/.test(place.text)) {
      // a new sentence brings its own end: "Will you pay?" becomes "You must pay."
      if (/[.!?]/.test(next[0]) && /[.!?]$/.test(words)) end++
      else words = words.slice(0, -1)
    }
    places.push({ start, end, right: words, joins })
  }
  places.sort((a, b) => a.start - b.start || b.end - a.end)
  const outer: typeof places = []
  for (const place of places) {
    const last = outer.at(-1)
    if (!last || place.start >= last.end) outer.push(place)
    else if (place.end > last.end) return null // one inside another is done with the larger one
  }
  let [out, at] = ['', 0]
  for (const { start, end, right, joins } of outer) {
    out += text.slice(at, start)
    if (!joins) out += right
    else if (/[^.]\.[ \t]*\n?[ \t]*$/.test(out)) out = out.replace(/\.\s*$/, ', ') + right
    else out += right[0].toUpperCase() + right.slice(1)
    at = end
    if (right) continue
    if (/^[ \t]*(?:\n|$|[.,;:!?)])/.test(text.slice(at)) && !/\n[ \t>]*$/.test(out)) out = out.replace(/[ \t]+$/, '')
    else if (/(?:^|\s)$/.test(out)) while (/[ \t]/.test(text[at] ?? '')) at++
  }
  return (out + text.slice(at)).replace(/\n{3,}/g, '\n\n').trim()
}

/** Without a sentence that the next one says again with more: "We refund nothing. We refund nothing unless we cancel." */
export function undoubled(text: string, before: string): string {
  const all = sentencesOf(text)
  return all.reduceRight((out, { text: sentence, start }, i) => {
    const words = sentence.replace(/[.!]$/, ''), next = all[i + 1]
    const again = next && words.length > 15 && next.text.startsWith(words) && /^[\s,.!]/.test(next.text.slice(words.length)) && !before.includes(text.slice(start, next.end))
    return again ? out.slice(0, start) + out.slice(next.start) : out
  }, text)
}
