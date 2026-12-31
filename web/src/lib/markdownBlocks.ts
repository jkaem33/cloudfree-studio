/**
 * Split Markdown that is still being streamed into top-level blocks, so only the last block
 * has to be parsed again when the next tokens arrive. The finished blocks keep their exact
 * text and can be memoised.
 *
 * A cut is made only where it cannot change the meaning: at a blank line outside a code fence,
 * when the next line starts a fresh top-level block (not indented, not a list item, which could
 * continue a loose list). Answers with link or footnote definitions are not cut at all.
 * Joining the blocks gives back the input exactly. The finished answer is rendered from the
 * whole text in one piece anyway.
 */

const FENCE = /^ {0,3}(`{3,}(?=[^`]*$)|~{3,})/
const LIST_ITEM = /^(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)/
/** Link reference or footnote definition: it acts on the whole document, not one block. */
const DEFINITION = /^ {0,3}\[[^\]\n]+\]:/m

function isBlank(line: string): boolean {
  return line.trim() === ''
}

/** Can a new, independent block start with this line (after a blank line)? */
function startsFreshBlock(line: string): boolean {
  if (isBlank(line)) return false
  if (line[0] === ' ' || line[0] === '\t') return false // indented: continuation or code
  if (LIST_ITEM.test(line)) return false // could be the next item of a loose list
  return true
}

/* ---------- limits, so that no text makes the window stand still ---------- */

const CHARS_MAX = 300_000, STEPS_MAX = 50_000_000
const BLANK = /^[ \t]*$/, UNDERLINE = /^[ \t]*(?:-+|=+)[ \t]*$/
/** What can end a bare address, in a row. At each sign of it, gfm reads on to the end of the row. */
const ENDS = /(?:&[a-z]+;|[!"'),.:;<>?\]_}~&*])+/gi
/** One mark at the start of a line that opens a list, a quote or a footnote, or goes on with it. */
const CONTAINER = /[ \t]*(?:>|(?:[-*+]|\d{1,9}[.)])(?=[ \t]|$)|\[\^(?:[^\]\\]|\\[^])*\]:)/y

function containersIn(line: string): number {
  let count = 0
  CONTAINER.lastIndex = line.startsWith('\ufeff') ? 1 : 0
  while (CONTAINER.test(line)) count++
  return count
}

/**
 * Is this too long to be parsed? Each list item, line of a quote and underlined heading costs the parser a walk over all
 * lines before it: 10,000 of them fit. They count in code too, because only the parser knows what is code, and a check that
 * guesses can be led astray. So do long rows of punctuation. Everything else is limited where the parser reads it
 * (`remarkLimits`).
 */
export function tooMuchMarkdown(text: string): boolean {
  if (text.length > CHARS_MAX) return true
  let lines = 0, steps = 0, inside = false, blank = true
  for (const line of text.split(/\r\n?|\n/)) {
    lines++
    if (BLANK.test(line)) {
      blank = true
      continue
    }
    const opened = containersIn(line)
    // only an empty line and then one without indentation surely end what is open
    inside = opened > 0 || (inside && !(blank && /^[^ \t]/.test(line)))
    blank = false
    if (inside || UNDERLINE.test(line)) steps += (lines + line.length) * Math.max(1, opened)
    for (const row of line.match(ENDS) ?? []) steps += row.length ** 2
    if (steps > STEPS_MAX) return true
  }
  return false
}

/** What the parser hands to an extension (micromark), as far as it is used here. */
type Code = number | null
type State = (code: Code) => State | undefined
interface Effects { enter(type: Part): unknown; exit(type: Part): unknown; consume(code: Code): void }
type Part = 'data' | 'lineEnding'
interface Reader { now(): { column: number; offset: number }; events: [string, { start: { offset: number } }][] }
interface Node { type: string; children?: Node[]; align?: unknown[]; value?: string; position?: { start: { offset?: number }; end: { offset?: number } } }

/** Steps over what stands before each sign in its paragraph, for the whole text. */
const WALKED_MAX = 200_000_000
/** A mark (emphasis, bracket) costs as much as this many other signs: about 2,000 marks fit into one paragraph. */
const MARK = 10
/** About 1,000 words into a paragraph. */
const FAR = 2_000
/** Searches in vain in one paragraph, how far to the right a list or a quote may begin, and cells of all tables. */
const VAIN_MAX = 30, COLUMN_MAX = 100, CELLS_MAX = 50_000

const LETTERS = 'abcdefghijklmnopqrstuvwxyz'
const WORD = `0123456789+-.${LETTERS}${LETTERS.toUpperCase()}`, MARKS = '*_~[]', SIGNS = '!&\\`$<'
const codes = (signs: string): ReadonlySet<Code> => new Set([...signs].map((one) => one.charCodeAt(0)))
const IN_WORD = codes(`${WORD}_`), ANY_SIGN = codes(MARKS + SIGNS)
const endsLine = (code: Code) => code === null || code < -2
/** Marks of a chat template: an answer about them means them as words, and HTML is not shown. */
const TEMPLATE_MARK = /^<\/?(?:think|tools|function|parameter|pad|bos|eos|unk|mask)>/

/** remark plugin: `<br>`, which models write in the cells of a table, is a new line. Other HTML is not shown. */
export function remarkLineBreaks() {
  const walk = (node: Node) => {
    if (node.type === 'html' && /^<br\s*\/?>$/i.test(node.value ?? '')) Object.assign(node, { type: 'break', value: undefined })
    node.children?.forEach(walk)
  }
  return walk
}

/**
 * remark plugin: limits that are counted while the parser reads, so nothing can stand for it as something else than what
 * was counted. Beyond them the rest of a paragraph is text without formatting. It comes behind the plugins with signs of
 * their own.
 */
export function remarkLimits(this: { data(): object }) {
  const data = this.data() as { micromarkExtensions?: unknown[]; fromMarkdownExtensions?: unknown[] }
  let walked = 0
  /** Asked at a sign before the parser's own rules; with `nok` they read it. */
  const rule = (cost: (reader: Reader) => number, words = false) => ({
    tokenize(this: Reader, effects: Effects, ok: State, nok: State): State {
      let all = false
      const text: State = (code) => {
        if (!endsLine(code) && (all || !ANY_SIGN.has(code))) {
          effects.consume(code)
          return text
        }
        effects.exit('data')
        return all ? line(code) : ok(code)
      }
      const line: State = (code) => {
        if (code === null) return ok(code)
        if (!endsLine(code)) {
          effects.enter('data')
          return text(code)
        }
        effects.enter('lineEnding')
        effects.consume(code)
        effects.exit('lineEnding')
        return line
      }
      return (code) => {
        walked += cost(this)
        all = walked > WALKED_MAX
        // at each word gfm looks back for an open bracket, for the sake of bare addresses; it finds them again afterwards
        if (!all && !(words && this.events.length > FAR)) return nok(code)
        effects.enter('data')
        return text(code)
      }
    },
  })
  /** A sign that looks for its end up to the end of the paragraph. After too often in vain, the next ones are text. */
  const search = (next = '') => {
    const vain = new WeakMap<object, number>(), follows = codes(next)
    // `add: 'after'` is asked once the parser's own rule has failed
    return [false, true].map((failed) => ({
      ...(failed && { add: 'after' }),
      tokenize(this: Reader, effects: Effects, ok: State, nok: State): State {
        const second: State = (code) => {
          if (next && !follows.has(code)) return nok(code)
          const count = vain.get(this) ?? 0
          if (failed) vain.set(this, count + 1)
          if (failed || count < VAIN_MAX) return nok(code)
          effects.exit('data')
          return ok(code)
        }
        return (code) => {
          effects.enter('data')
          effects.consume(code)
          return second
        }
      },
    }))
  }
  // asked wherever a list, a quote or a footnote could begin, inside of those that are open
  const depth = {
    tokenize(this: Reader, _effects: Effects, _ok: State, nok: State): State {
      return (code) => {
        if (this.now().column > COLUMN_MAX) throw new RangeError('Markdown nested too deeply')
        return nok(code)
      }
    },
  }
  /** `previous` as in the parser's own rules: a row of the same sign, and a word, is one thing. */
  const at = (signs: string, rules: object[], same = (code: Code, sign: number) => code === sign) => Object.fromEntries([...signs].map((char) => {
    const sign = char.charCodeAt(0)
    return [sign, rules.map((one) => ({ ...one, previous: (code: Code) => !same(code, sign) }))]
  }))
  const steps = (reader: Reader) => reader.events.length
  const sign = rule(steps), mark = rule((reader) => steps(reader) * MARK)
  // a closing bracket copies what stands between it and the opening one, and goes over it a few times
  const close = rule((reader) => steps(reader) * MARK + 4 * (reader.now().offset - (reader.events[0]?.[1].start.offset ?? 0)))
  const inWord = (code: Code) => IN_WORD.has(code)
  ;(data.micromarkExtensions ??= []).push({
    text: {
      ...at(MARKS, [mark]), ...at(SIGNS, [sign]), ...at(WORD, [rule(steps, true)], inWord), ...at('wW', [rule(steps, true), ...search('wW')], inWord),
      ...at('`', [sign, ...search()]), ...at('$', [sign, ...search('$')]), ...at('<', [sign, ...search('!?')]), ...at(']', [close, ...search('(')]),
    },
    string: at('&\\', [sign]),
    document: at('>*+-[0123456789', [depth]),
  })

  // Afterwards gfm looks for bare addresses in each text, from each "www." to the next blank. Not in such a text:
  const far = (text = '') => text.split(/\s+/).some((part) => part.length > FAR && (part.match(/www\.|https?:/gi)?.length ?? 0) > VAIN_MAX)
  const nodes = (tree: Node, see: (node: Node) => void) => {
    const open = [tree]
    for (let node; (node = open.pop()); ) {
      see(node)
      for (const child of node.children ?? []) open.push(child)
    }
  }
  ;(data.fromMarkdownExtensions ??= []).unshift({ transforms: [(tree: Node) => nodes(tree, (node) => {
    if (node.type === 'text' && far(node.value)) node.type = 'words'
  })] })

  return (tree: Node, file: { value: unknown }) => {
    let cells = 0
    nodes(tree, (node) => {
      if (node.type === 'words' || (node.type === 'html' && TEMPLATE_MARK.test(node.value ?? ''))) node.type = 'text'
      // short rows are filled up: a few characters can be millions of cells
      if (node.type === 'table' && (cells += (node.align?.length ?? 0) * (node.children?.length ?? 0)) > CELLS_MAX) {
        node.type = 'code'
        node.value = String(file.value).slice(node.position?.start.offset, node.position?.end.offset)
        delete node.children
      }
    })
  }
}

export function splitMarkdownBlocks(text: string): string[] {
  if (!text) return []
  // [x]: url and [^1]: … resolve across blocks: parse such an answer in one piece
  if (DEFINITION.test(text)) return [text]
  const lines = text.split('\n')
  const blocks: string[] = []
  let start = 0 // index of the first line of the current block
  let fence: { char: string; len: number } | null = null
  let sawBlank = false
  let hasContent = false // the current block has a non-blank line

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    if (fence) {
      const m = FENCE.exec(line)
      if (m && m[1][0] === fence.char && m[1].length >= fence.len && line.trim() === m[1]) fence = null
      continue
    }
    if (isBlank(line)) {
      sawBlank = true
      continue
    }
    if (sawBlank && hasContent && startsFreshBlock(line)) {
      // lines start..i-1 (incl. the blank lines) form a finished block
      blocks.push(lines.slice(start, i).join('\n') + '\n')
      start = i
    }
    sawBlank = false
    hasContent = true
    const m = FENCE.exec(line)
    if (m) fence = { char: m[1][0], len: m[1].length }
  }
  blocks.push(lines.slice(start).join('\n'))
  return blocks
}
