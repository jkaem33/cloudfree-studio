/** A passage taken over with "Quote" (useChatFlow), or typed the way mails quote: every line begins with "> ". */
const QUOTED = /^>(?: |$)/

export interface TextPart {
  quote: boolean
  text: string
}

/** An own message in pieces, quotes without their signs. */
export function quoteParts(text: string): TextPart[] {
  if (!/^>(?: |$)/m.test(text)) return [{ quote: false, text }]
  const parts: { quote: boolean; lines: string[] }[] = []
  for (const line of text.split('\n')) {
    const quote = QUOTED.test(line)
    if (parts.at(-1)?.quote !== quote) parts.push({ quote, lines: [] })
    parts.at(-1)!.lines.push(quote ? line.slice(2) : line)
  }
  return parts.map(({ quote, lines }) => ({ quote, text: lines.join('\n').replace(/^\n+|\s+$/g, '') })).filter((p) => p.text)
}

/** What the person wrote themselves, for a line that names the message; only quotes: those, without their signs. */
export function ownWords(text: string): string {
  const parts = quoteParts(text)
  const own = parts.filter((p) => !p.quote)
  return (own.length ? own : parts).map((p) => p.text).join('\n').trim()
}
