/**
 * A check at every loop of a script, so that an endless one ends after a few seconds. In WebKit the page of a frame
 * runs in the same process as Studio: without this, one `while (true)` of a model would freeze the whole window.
 * The script is only split into its tokens. What cannot be read for certain stays exactly as it was.
 */
interface Token { text: string; at: number; end: number }

const WORD = /[\p{L}\p{N}_$#\\]/u
const VALUE_BEFORE = /^(?:[\p{L}\p{N}_$#\\]|["'`)\]}])/u
// after these words a slash begins a regular expression
const KEYWORDS = new Set(['return', 'typeof', 'case', 'in', 'of', 'delete', 'void', 'throw', 'new', 'else', 'do', 'instanceof', 'yield', 'await'])

/** null: not a script this can read. */
function tokens(code: string): Token[] | null {
  const found: Token[] = []
  // open template literals: how many "{" are open inside the `${…}` of each
  const templates: number[] = []
  let i = 0
  /** Reads on in a template literal; true: it went into a `${`. */
  function template(): boolean | null {
    for (; i < code.length; i++) {
      if (code[i] === '\\') i++
      else if (code[i] === '`') { i++; return false }
      else if (code[i] === '$' && code[i + 1] === '{') { i += 2; return true }
    }
    return null
  }
  while (i < code.length) {
    const at = i, c = code[i], two = code.slice(i, i + 2)
    if (/\s/.test(c)) { i++; continue }
    if (two === '//' || two === '<!') {
      while (i < code.length && !/[\n\r\u2028\u2029]/.test(code[i])) i++
      continue
    }
    if (two === '/*') {
      const end = code.indexOf('*/', i + 2)
      if (end < 0) return null
      i = end + 2
      continue
    }
    const last = found.at(-1)
    if (c === '"' || c === "'") {
      for (i++; i < code.length && code[i] !== c; i++) {
        if (code[i] === '\\') i++
        else if (code[i] === '\n') return null
      }
      if (i++ >= code.length) return null
    } else if (c === '`') {
      i++
      const inside = template()
      if (inside === null) return null
      if (inside) templates.push(0)
    } else if (c === '}' && templates.at(-1) === 0) {
      i++
      const again = template()
      if (again === null) return null
      if (!again) templates.pop()
      found.push({ text: '`', at, end: i })
      continue
    } else if (c === '/' && !(last && VALUE_BEFORE.test(last.text) && !KEYWORDS.has(last.text))) {
      let group = false
      for (i++; i < code.length && (group || code[i] !== '/'); i++) {
        if (code[i] === '\\') i++
        else if (code[i] === '\n') return null
        else if (code[i] === '[') group = true
        else if (code[i] === ']') group = false
      }
      if (i++ >= code.length) return null
      while (i < code.length && WORD.test(code[i])) i++
      found.push({ text: '"', at, end: i })
      continue
    } else if (WORD.test(c)) {
      while (i < code.length && WORD.test(code[i])) i++
      found.push({ text: code.slice(at, i), at, end: i })
      continue
    } else i++
    if (templates.length) {
      if (c === '{') templates[templates.length - 1]++
      if (c === '}') templates[templates.length - 1]--
    }
    found.push({ text: c, at, end: i })
  }
  return templates.length ? null : found
}

export function guardLoops(code: string): string {
  if (!/\b(?:for|while)\b/.test(code)) return code
  const list = tokens(code)
  if (!list) return code
  const added: { at: number; text: string }[] = []
  for (let n = 0; n < list.length; n++) {
    const word: string = list[n].text
    if ((word !== 'while' && word !== 'for') || list[n - 1]?.text === '.') continue
    const open = word === 'for' && list[n + 1]?.text === 'await' ? n + 2 : n + 1
    if (list[open]?.text !== '(') continue
    const semicolons: number[] = []
    let depth = 0, close = open
    for (; close < list.length; close++) {
      const text = list[close].text
      if ('([{'.includes(text)) depth++
      else if (')]}'.includes(text) && --depth === 0) break
      else if (text === ';' && depth === 1) semicolons.push(close)
    }
    if (close >= list.length) return code
    // around a condition, or alone where the loop has none
    const around = (from: number, to: number) => {
      if (to - from < 2) added.push({ at: list[from].end, text: '__loop()' })
      else added.push({ at: list[from].end, text: '__loop()&&(' }, { at: list[to - 1].end, text: ')' })
    }
    if (word === 'while') {
      if (close - open > 1) around(open, close)
    } else if (semicolons.length === 2) around(semicolons[0], semicolons[1])
    else if (!semicolons.length && list[close + 1]?.text === '{') added.push({ at: list[close + 1].end, text: '__loop();' })
  }
  let text = '', done = 0
  // stable: what was added first at one place stays first
  for (const { at, text: extra } of added.sort((a, b) => a.at - b.at)) {
    text += code.slice(done, at) + extra
    done = at
  }
  return text + code.slice(done)
}
