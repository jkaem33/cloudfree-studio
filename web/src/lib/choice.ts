/** A question the model asks with buttons: a code block with the language `choice` (chat_context.py, "context.choice"). */
export interface Choice {
  question: string
  options: string[]
  /** Several may be picked. */
  multiple: boolean
}

const MOST = 8
const text = (v: unknown) => (typeof v === 'string' ? v.trim() : typeof v === 'number' ? String(v) : '')

/** null: not a question with at least two answers; the block then stays code. */
export function parseChoice(code: string): Choice | null {
  try {
    const data = JSON.parse(code) as Record<string, unknown> | null
    const options = (Array.isArray(data?.options) ? data.options : [])
      .map((o) => text(o) || text((o as { label?: unknown } | null)?.label)).filter(Boolean)
    const unique = [...new Set(options)].slice(0, MOST)
    const question = text(data?.question)
    return question && unique.length > 1 ? { question, options: unique, multiple: data?.multiple === true } : null
  } catch {
    return null
  }
}

const BLOCK = /^([ \t]*)(```+|~~~+)[ \t]*choice[ \t]*\r?\n([\s\S]*?)\r?\n?[ \t]*\2[ \t]*$/gm

/** The same as text, for copies, files and the voice: the question and its answers as a list. */
export function plainChoices(content: string): string {
  if (!content.includes('choice')) return content
  return content.replace(BLOCK, (all, _indent, _fence, code: string) => {
    const c = parseChoice(code)
    return c ? `**${c.question}**\n\n${c.options.map((o) => `- ${o}`).join('\n')}` : all
  })
}

/** The text ends with a question that waits for a click. */
export const asksChoice = (content: string) => content.includes('choice') && plainChoices(content) !== content
