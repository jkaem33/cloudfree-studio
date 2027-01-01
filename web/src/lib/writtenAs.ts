import remarkGfm from 'remark-gfm'

/**
 * What people write in German (and models with them) that Markdown reads as something else. The server reads it the same
 * way for exports (markdown_html.py: `_plain_stars`, `_mark`, `_numbers`).
 */

type Code = number | null
type State = (code: Code) => State | undefined
interface Token { type: string; _open?: boolean; _close?: boolean }
interface Effects { enter(type: string): Token; exit(type: string): Token; consume(code: Code): void; check(construct: object, ok: State, nok: State): State }
interface Reader { previous: Code; events: [string, Token][]; sliceSerialize(token: Token): string }
interface Node { type: string; ordered?: boolean | null; children?: Node[]; position?: { start: { offset?: number } }; data?: { hProperties?: Record<string, unknown> } }

const STAR = 42, TILDE = 126, BACKSLASH = 92
/** How far ahead of a star its counterpart is looked for. */
const AHEAD = 1_000
const isLetter = (code: Code) => code !== null && code > 0 && /[\p{L}\p{N}]/u.test(String.fromCharCode(code))
const endsPhrase = (code: Code) => code !== null && code > 0 && /[^\P{P}\p{Ps}]|\p{S}/u.test(String.fromCharCode(code))
const isBlank = (code: Code) => code === null || code < 0 || code === 32
const endsLine = (code: Code) => code === null || code < -2

/** Tables, lists with boxes and "~~struck~~". One "~" is a sign of its own: "10~15 Minuten", "~5 €". */
export const gfm: [typeof remarkGfm, { singleTilde: boolean }] = [remarkGfm, { singleTilde: false }]

/** Does this word begin with a star that may open, as in "*Haus*tür"? */
function opened(reader: Reader): boolean {
  for (let i = reader.events.length - 1, left = 40; i >= 0 && left; i--, left--) {
    const [phase, token] = reader.events[i]
    if (phase !== 'exit') continue
    if (token.type === 'attentionSequence') return reader.sliceSerialize(token) === '*'
    if (token.type === 'lineEnding' || (token.type === 'data' && /\s/.test(reader.sliceSerialize(token)))) return false
  }
  return false
}

/**
 * remark plugin: a single star between two letters stands for itself ("Nutzer*innen und Bürger*innen", "3*4"). It is a
 * mark only where it clearly belongs to one at the edge of the same word: "*Haus*tür", "Haus*tür*". Bold and struck text
 * ends behind a sign also where the blank is missing: "**Hinweis:**Text", "~~19,90 €~~14,90 €".
 */
export function remarkPlainStars(this: { data(): object }) {
  const data = this.data() as { micromarkExtensions?: unknown[] }
  const star = {
    name: 'plainStar',
    previous: isLetter,
    tokenize(this: Reader, effects: Effects, ok: State, nok: State): State {
      if (!isLetter(this.previous)) return nok // `previous` is asked only behind other text
      const opens = opened(this)
      const ahead = {
        partial: true,
        tokenize(look: Effects, plain: State, mark: State): State {
          let word = '', inWord = true, before: Code = null, left = AHEAD
          const next: State = (code) => {
            if (endsLine(code) || !left--) return (opens ? mark : plain)(code)
            if (isBlank(code)) inWord = false
            if (!inWord && !opens) return plain(code)
            look.consume(code)
            if (code === STAR) return after
            if (inWord) word += String.fromCharCode(code!)
            before = code
            return code === BACKSLASH ? skip : next
          }
          const skip: State = (code) => {
            if (endsLine(code)) return next(code)
            look.consume(code)
            before = code
            return next
          }
          const after: State = (code) => {
            const closes = !isBlank(before) && !isLetter(code) && code !== STAR
            const own = inWord && closes ? opens || /^in(nen)?(?![\p{L}\p{N}])/iu.test(word) : !opens || closes
            return (own ? plain : mark)(code)
          }
          return (code) => {
            if (!isLetter(code)) return mark(code)
            look.enter('data')
            return next(code)
          }
        },
      }
      return (code) => {
        effects.enter('data')
        effects.consume(code)
        effects.exit('data')
        return effects.check(ahead, ok, nok)
      }
    },
  }
  const end = (sign: number, type: string) => ({
    name: 'phraseEnd',
    tokenize(this: Reader, effects: Effects, ok: State, nok: State): State {
      // without one that opens, the run belongs to the parser, which also pairs what is marked here
      const ends = endsPhrase(this.previous) && !(sign === TILDE && this.previous === TILDE)
        && this.events.some(([phase, token]) => phase === 'exit' && token.type === type && token._open)
      let size = 0
      const next: State = (code) => {
        if (code === sign) {
          effects.consume(code)
          size++
          return next
        }
        if (size < 2 || (sign === TILDE && size > 2) || isBlank(code) || /\s/.test(String.fromCharCode(code!))) return nok(code)
        const run = effects.exit(type)
        run._open = run._close = true
        return ok(code)
      }
      return (code) => {
        if (!ends) return nok(code)
        effects.enter(type)
        return next(code)
      }
    },
  })
  ;(data.micromarkExtensions ??= []).push({ text: { [STAR]: [star, end(STAR, 'attentionSequence')], [TILDE]: end(TILDE, 'strikethroughSequenceTemporary') } })
}

const ITEM = /^(\d{1,9})[.)]\s*([*_]*(?:J[aä]n(?:uar|ner)?|Feb(?:ruar|er)?|März?|Apr(?:il)?|Mai|Juni?|Juli?|Aug(?:ust)?|Sept?(?:ember)?|Okt(?:ober)?|Nov(?:ember)?|Dez(?:ember)?)(?![\p{L}\p{N}]))?/iu

/**
 * The numbers of a list as they are written: "14. Mai … / 16. Mai …" are no 14 and 15. Null if counting from the first
 * gives the same, or if a 1 or 0 comes twice in a row: then the list is meant to be counted, unless it is the first of
 * a month.
 */
export function writtenNumbers(list: Node, source: string): number[] | null {
  if (!list.ordered || !list.children?.length) return null
  const items = list.children.map(({ position }) => ITEM.exec(source.slice(position?.start.offset ?? 0, (position?.start.offset ?? 0) + 40)))
  const numbers = items.map((item) => Number(item?.[1] ?? NaN))
  const asCounted = numbers.every((n, i) => n === numbers[0] + i)
  return asCounted || numbers.some((n, i) => Number.isNaN(n) || (n < 2 && n === numbers[i - 1] && !items[i]![2])) ? null : numbers
}

/** remark plugin: `writtenNumbers` for the page. */
export function remarkWrittenNumbers() {
  return (tree: Node, file: { value: unknown }) => {
    const source = String(file.value)
    const open = [tree]
    for (let node; (node = open.pop()); ) {
      writtenNumbers(node, source)?.forEach((value, i) => { node!.children![i].data = { hProperties: { value } } })
      open.push(...(node.children ?? []))
    }
  }
}
