/** Signs nobody sees: control and format characters, private and unassigned ones, fillers that look like nothing. */
const HIDDEN = '[\\p{Cc}\\p{Cf}\\p{Cs}\\p{Co}\\p{Cn}\\p{Zl}\\p{Zp}\\p{Default_Ignorable_Code_Point}\\u2800\\u{1d159}]'
/** What an emoji can be made of (digits too), or one sign nobody sees. */
const PART = new RegExp(`[\\p{Emoji}\\p{Emoji_Component}]+|${HIDDEN}`, 'gu')
const ONE = new RegExp(HIDDEN, 'gu')
/** In an emoji that Unicode lists, joiners and selectors belong to the picture, and keyboards put one selector behind
 *  those that are pictures anyway (⚡). Anywhere else nobody sees them. The same holds for ⚡ with and without a selector
 *  in one text: a row of them could carry a message. */
const LISTED = (() => {
  try {
    return new RegExp(`\\p{Emoji_Presentation}\\ufe0f|\\p{RGI_Emoji}|(?<one>${HIDDEN})`, 'gv')
  } catch {
    return null // a browser from before 2023 spells them out
  }
})()

function spell(sign: string): string {
  if (sign === '\n' || sign === '\t') return sign
  const code = sign.codePointAt(0) ?? 0
  return code > 0xffff ? `\\u{${code.toString(16)}}` : `\\u${code.toString(16).padStart(4, '0')}`
}

/** The pictures that stand in this text both with a selector behind them and without. */
function mixed(text: string): Set<string> {
  const [bare, marked] = [new Set<string>(), new Set<string>()]
  if (text.includes('\ufe0f')) for (const [, picture, selector] of text.matchAll(/(\p{Emoji_Presentation})(\ufe0f?)/gu)) (selector ? marked : bare).add(picture)
  return new Set([...marked].filter((picture) => bare.has(picture)))
}

/** Signs that turn or hide text become readable: what stands on the screen is all there is. */
export const plain = (text: string) => {
  const both = mixed(text)
  return text.replace(PART, (part) => {
    if (part.search(ONE) < 0) return part
    if (!LISTED) return part.replace(ONE, spell)
    return part.replace(LISTED, (all, one?: string) => {
      if (one !== undefined) return spell(one)
      const picture = all.endsWith('\ufe0f') ? all.slice(0, -1) : ''
      return both.has(picture) ? picture + spell('\ufe0f') : all
    })
  })
}

/** Does the text hold a sign that `plain` has to spell out? */
export const hidesText = (text: string) => plain(text) !== text
