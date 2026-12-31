/**
 * Two things people write in German (and models with them) that Markdown reads as something else. The server reads them
 * the same way for exports (markdown_html.py: `_plain_stars`, `_numbers`).
 */

type Code = number | null
type State = (code: Code) => State | undefined
interface Token { type: string }
interface Effects { enter(type: 'data'): unknown; exit(type: 'data'): unknown; consume(code: Code): void; check(construct: object, ok: State, nok: State): State }
interface Reader { previous: Code; events: [string, Token][]; sliceSerialize(token: Token): string }
interface Node { type: string; ordered?: boolean | null; children?: Node[]; position?: { start: { offset?: number } }; data?: { hProperties?: Record<string, unknown> } }

const STAR = 42, BACKSLASH = 92
/** How far ahead of a star its counterpart is looked for. */
const AHEAD = 1_000
const isLetter = (code: Code) => code !== null && code > 0 && /[\p{L}\p{N}]/u.test(String.fromCharCode(code))
const isBlank = (code: Code) => code === null || code < 0 || code === 32
const endsLine = (code: Code) => code === null || code < -2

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
 * mark only where it clearly belongs to one at the edge of the same word: "*Haus*tür", "Haus*tür*".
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
            const own = inWord && closes ? opens || /^in(nen)?$/i.test(word) : !opens || closes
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
  ;(data.micromarkExtensions ??= []).push({ text: { [STAR]: star } })
}

/**
 * The numbers of a list as they are written: "14. Mai … / 16. Mai …" are no 14 and 15. Null if counting from the first
 * gives the same, or if two in a row are equal: then the list is meant to be counted.
 */
export function writtenNumbers(list: Node, source: string): number[] | null {
  if (!list.ordered || !list.children?.length) return null
  const numbers = list.children.map((item) => Number(/^\d{1,9}/.exec(source.slice(item.position?.start.offset ?? 0).slice(0, 9))?.[0] ?? NaN))
  const asCounted = numbers.every((n, i) => n === numbers[0] + i)
  return asCounted || numbers.some((n, i) => Number.isNaN(n) || n === numbers[i - 1]) ? null : numbers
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
