/**
 * Formulas in Qwen's answers. Qwen writes LaTeX as $…$, $$…$$, \(…\) or \[…\]. remark-math
 * understands only dollars, and a single $ is risky in German text ("kostet 5 $ und 10 $"),
 * so Studio turns single-dollar math into double dollars only when it clearly is math, and
 * leaves code (fences and inline code) alone. The KaTeX renderer itself loads lazily.
 */

/** Split into code and prose, so formulas are never looked for inside code. */
function segments(text: string): { code: boolean; text: string }[] {
  const out: { code: boolean; text: string }[] = []
  const re = /(^|\n)( {0,3})(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:\n {0,3}\3[`~]*[ \t]*(?=\n|$)|$)|(?<!`)(`+)(?!`)[\s\S]*?[^`]\4(?!`)/g
  let last = 0
  for (let m = re.exec(text); m; m = re.exec(text)) {
    const start = m.index + (m[1] ? m[1].length : 0)
    if (start > last) out.push({ code: false, text: text.slice(last, start) })
    out.push({ code: true, text: text.slice(start, re.lastIndex) })
    last = re.lastIndex
  }
  if (last < text.length) out.push({ code: false, text: text.slice(last) })
  return out
}

const MATHY = /[\\^_=<>{}]|^[A-Za-z]$|^[A-Za-z0-9]+\s*[+\-*/]\s*[A-Za-z0-9]+$/
const SINGLE = /(^|[^\\$\w])\$(?![\s$])([^$\n]{1,300}?)(?<![\s\\])\$(?![\w$])/g
const PROBE = /\$\$|\\\(|\\\[|\$[^$\n]+\$/

/** Rough check: could there be a formula at all? (Decides whether KaTeX loads.) */
export function mightHaveMath(text: string): boolean {
  return PROBE.test(text)
}

/** `replace` up to the last closing mark. Behind it each opening mark would look for one up to the end of the text. */
function pairs(text: string, close: string, pattern: RegExp, by: (all: string, body: string) => string): string {
  const last = text.lastIndexOf(close)
  return last < 0 ? text : text.slice(0, last + close.length).replace(pattern, by) + text.slice(last + close.length)
}

function prose(text: string): string {
  // \[ … \] becomes display math on its own lines, \( … \) inline math
  const display = pairs(text, '\\]', /\\\[([\s\S]+?)\\\]/g, (_m, body) => `\n$$\n${body.trim()}\n$$\n`)
  const inline = pairs(display, '\\)', /\\\(([\s\S]+?)\\\)/g, (_m, body) => `$$${body.trim()}$$`)
  // $x^2$ becomes $$x^2$$ – only when the inside looks like math, not like prices
  return inline.replace(SINGLE, (m, pre: string, body: string) => (MATHY.test(body.trim()) ? `${pre}$$${body}$$` : m))
}

/** Markdown with formulas in the form remark-math (without single dollars) understands. */
export function normalizeMath(text: string): string {
  if (!mightHaveMath(text)) return text
  return segments(text)
    .map((s) => (s.code ? s.text : prose(s.text)))
    .join('')
}
