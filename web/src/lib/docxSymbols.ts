/* Word's normal bullets and check boxes are characters of the fonts Symbol and Wingdings, stored at private places
   (U+F000 to U+F0FF) or as plain letters. Browsers draw them as empty boxes, so they become the real characters. */

/** From `start` on, one character each; a space means: not known here. */
const from = (start: number, chars: string) => [...chars].flatMap((c, i): [number, string][] => (c === ' ' ? [] : [[start + i, c]]))

const SYMBOL = new Map([
  [0x20, ' '] as [number, string],
  ...from(0x21, '!∀#∃%&∋()∗+,−./0123456789:;<=>?≅ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ[∴]⊥_‾αβχδεφγηιϕκλμνοπθρστυϖωξψζ{|}∼'),
  ...from(0xa0, '€ϒ′≤⁄∞ƒ♣♦♥♠↔←↑→↓°±″≥×∝∂•÷≠≡≈…⏐⎯↵ℵℑℜ℘⊗⊕∅∩∪⊃⊇⊄⊂⊆∈∉∠∇®©™∏√⋅¬∧∨⇔⇐⇑⇒⇓◊⟨®©™∑⎛⎜⎝⎡⎢⎣⎧⎨⎩⎪ ⟩∫⌠⎮⌡⎞⎟⎠⎤⎥⎦⎫⎬⎭'),
])
const WINGDINGS = new Map([
  [0x20, ' '] as [number, string],
  ...from(0x21, '✏✂✁    ☎✆✉           ⌛⌨      ✇✍ ✌   ☜☞☝☟ ☺ ☹ ☠  ✈☼ ❄ ✞ ✠✡☪☯  ♈♉♊♋♌♍♎♏♐♑♒♓  ●❍■□ ❑❒⬧⧫◆❖⬥⌧ ⌘❀✿❝❞ ⓪①②③④⑤⑥⑦⑧⑨⑩⓿❶❷❸❹❺❻❼❽❾❿'),
  ...from(0x9e, '·•▪○  ◉◎ ▪☐ ✦★✶✴✹✵ ⌖   ✪✰'),
  ...from(0xd5, '⌫⌦ ➢   ➲  ←→↑↓↖↗↙↘ ➔      ⇦⇨⇧⇩⇔⇳    ▪▫✗✓☒☑'),
])
const TABLES: [RegExp, Map<number, string>][] = [
  [/wingdings\W?2/i, new Map([...from(0x4f, '✗✓☒☑☒☒'), ...from(0x97, '●'), ...from(0xa2, '■□')])],
  [/wingdings\W?3/i, new Map([...from(0x21, '←→↑↓'), ...from(0x70, '▲▼△▽◀▶◁▷◣◢◤◥◂▸▴')])],
  [/wingdings/i, WINGDINGS],
  [/webdings/i, new Map([...from(0x33, '◀▶▲▼'), ...from(0x61, '✔ □   ■      ●   ✖')])],
]

export const isSymbolFont = (font: string) => /symbol|wingdings|webdings/i.test(font) && !/segoe/i.test(font)

/** The text in real characters, or null if one of them is not known: then the font of the file has to do it. */
export function realSymbols(text: string, font: string): string | null {
  const table = TABLES.find(([name]) => name.test(font))?.[1] ?? SYMBOL
  const symbols = isSymbolFont(font)
  let out = ''
  for (const c of text) {
    const code = c.codePointAt(0)!
    const place = code >= 0xf000 && code <= 0xf0ff ? code - 0xf000 : code
    if (place === code && (!symbols || code > 0xff)) out += c
    else {
      const real = table.get(place)
      if (!real) return null
      // the sign for "as text": otherwise some systems draw a colored emoji
      out += real > '\u2000' && /\p{Emoji}/u.test(real) ? `${real}\ufe0e` : real
    }
  }
  return out
}
