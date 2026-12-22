/**
 * The parts of a JSON text without the space between them, from `at` on. Strings are searched for
 * their closing quote: a regular expression for a whole string gives up on a very long one, and
 * WebKit (the Mac app) then drops the rest without an error.
 */
function* scan(source: string, at = 0): Generator<{ token: string; end: number }> {
  const part = /["{}[\],:]|[^\s{}[\],:"]+/g
  part.lastIndex = at
  for (let m = part.exec(source); m; m = part.exec(source)) {
    if (m[0] === '"') part.lastIndex = closing(source, m.index)
    yield { token: source.slice(m.index, part.lastIndex), end: part.lastIndex }
  }
}
/** Where the string that starts at `quote` ends: after the next quote with an even number of backslashes before it. */
function closing(source: string, quote: number) {
  for (let end = source.indexOf('"', quote + 1); end >= 0; end = source.indexOf('"', end + 1)) {
    let slash = end
    while (source[slash - 1] === '\\') slash--
    if ((end - slash) % 2 === 0) return end + 1
  }
  return source.length
}

/**
 * Indents JSON without changing a single value: numbers, escapes and repeated keys stay as they
 * are written. (JSON.parse + stringify rounds 12345678901234567890, turns 1.10 into 1.1 and
 * drops all but the last of repeated keys.) Throws SyntaxError if the text is not JSON.
 */
export function formatJson(source: string): { text: string; repeated: string[] } {
  const value = JSON.stringify(JSON.parse(source))
  const tokens = Array.from(scan(source), part => part.token)
  const repeated = new Set<string>()
  // one entry per open bracket: the keys seen in it (a list has none)
  const open: Set<string>[] = []
  let text = ''
  const line = () => '\n' + '  '.repeat(open.length)
  tokens.forEach((token, i) => {
    if (token === '{' || token === '[') {
      open.push(new Set())
      text += token
      if (tokens[i + 1] !== '}' && tokens[i + 1] !== ']') text += line()
    } else if (token === '}' || token === ']') {
      open.pop()
      if (tokens[i - 1] !== '{' && tokens[i - 1] !== '[') text += line()
      text += token
    } else if (token === ',') text += token + line()
    else if (token === ':') text += ': '
    else {
      if (tokens[i + 1] === ':') {
        const key: string = JSON.parse(token)
        if (open.at(-1)!.has(key)) repeated.add(key)
        open.at(-1)!.add(key)
      }
      text += token
    }
  })
  // the result takes the place of the input: better no formatting than a loss
  if (JSON.stringify(JSON.parse(text)) !== value) throw new SyntaxError('Formatting changed the JSON')
  return { text, repeated: [...repeated] }
}

/** The first complete JSON object or list in an answer, whatever the model wrote around it. Throws SyntaxError. */
export function firstJson(answer: string): string {
  for (let start = answer.search(/[[{]/); start >= 0; start = next(answer, start)) {
    let depth = 0
    for (const { token, end } of scan(answer, start)) {
      if (token === '{' || token === '[') depth++
      else if (token === '}' || token === ']') depth--
      if (depth) continue
      const found = answer.slice(start, end)
      try { JSON.parse(found); return found } catch { break }
    }
  }
  throw new SyntaxError('No JSON')
}
const next = (text: string, after: number) => {
  const at = text.slice(after + 1).search(/[[{]/)
  return at < 0 ? -1 : after + 1 + at
}
