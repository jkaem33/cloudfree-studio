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

/** The answer of the model as a passage: without the marks, and without a code fence the passage did not have. */
export function passageFrom(answer: string, before: string): string {
  let out = answer.trim()
  const marked = /<passage>([\s\S]*?)<\/passage>/i.exec(out)
  out = (marked ? marked[1] : out.replace(/<\/?passage>/gi, '')).trim()
  const fence = /^```(?:markdown|md|text)?\n([\s\S]*?)\n```$/.exec(out)
  if (fence && !before.startsWith('```') && !fence[1].includes('```')) out = fence[1].trim()
  return out
}
