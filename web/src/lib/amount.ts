import { formatNumber } from '../i18n'

/** What the model counts are pieces of words. People get the same amount in pages and words: always "about". */
export const PAGE_TOKENS = 500
const WORDS_PER_TOKEN = 0.6

export const pagesIn = (tokens: number) => Math.max(1, Math.round(tokens / PAGE_TOKENS))

/** Two digits are enough for an estimate: 1,900 instead of 1,873. */
export function wordsIn(tokens: number): number {
  const words = tokens * WORDS_PER_TOKEN
  const step = 10 ** Math.max(0, Math.floor(Math.log10(words || 1)) - 1)
  return Math.max(1, Math.round(words / step) * step)
}

/** Words per second as text; a half matters only while it is slow. */
export function wordRate(tokensPerSecond: number): string {
  const rate = tokensPerSecond * WORDS_PER_TOKEN
  return formatNumber(rate, { maximumFractionDigits: rate < 10 ? 1 : 0 })
}
