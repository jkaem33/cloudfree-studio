/** Signs nobody sees: control and format characters, private and unassigned ones, fillers that look like nothing. */
const HIDDEN = /[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Cn}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}\u2800]/gu
const PICTURE = /^[\p{Extended_Pictographic}\p{Emoji_Modifier}\p{Regional_Indicator}]$/u
const KEEPS_SELECTOR = /^[\p{Emoji}]$/u

/** Part of an emoji: the selector behind a sign that is one, and the joiner between two of them. */
function inEmoji(text: string, at: number, sign: string): boolean {
  const before = Array.from(text.slice(Math.max(0, at - 3), at))
  const last = before[before.length - 1] ?? ''
  if (sign === '\ufe0f') return KEEPS_SELECTOR.test(last)
  if (sign !== '\u200d') return false
  const base = last === '\ufe0f' ? before[before.length - 2] ?? '' : last
  return PICTURE.test(base) && PICTURE.test(String.fromCodePoint(text.codePointAt(at + 1) ?? 0))
}

/** Signs that turn or hide text become readable: what stands on the screen is all there is. */
export const plain = (text: string) => text.replace(HIDDEN, (sign, at: number) => {
  if (sign === '\n' || sign === '\t' || inEmoji(text, at, sign)) return sign
  const code = sign.codePointAt(0) ?? 0
  return code > 0xffff ? `\\u{${code.toString(16)}}` : `\\u${code.toString(16).padStart(4, '0')}`
})

/** Does the text hold a sign that `plain` has to spell out? */
export const hidesText = (text: string) => plain(text) !== text
