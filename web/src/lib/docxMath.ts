import type { HElement } from 'docx-preview'

/* Formulas of a Word file as MathML. docx-preview knows only a part of them: it leaves out an index with an exponent
   or a bar over a letter without a word, and gives up on the whole file at a bracket without properties. */

const NS = 'http://www.w3.org/1998/Math/MathML'
const el = (tagName: string, children: HElement['children'], props: Record<string, string> = {}): HElement => ({ ns: NS, tagName, children, ...props })
const op = (text: string, props?: Record<string, string>) => el('mo', [text], props)

const kids = (node: Element | undefined, name?: string) => [...(node?.children ?? [])].filter((c) => (name ? c.localName === name : true))
const kid = (node: Element | undefined, name: string) => kids(node, name)[0]
/** The value of a property like `<m:chr m:val="∑"/>`; undefined: not said. */
function said(node: Element, name: string): string | undefined {
  const found = kid(kid(node, `${node.localName}Pr`), name)
  return found && ([...found.attributes].find((a) => a.localName === 'val')?.value ?? '')
}
const yes = (value: string | undefined) => value !== undefined && !/^(0|false|off)$/.test(value)

const OPENWORK: Record<string, string> = { C: 'ℂ', H: 'ℍ', N: 'ℕ', P: 'ℙ', Q: 'ℚ', R: 'ℝ', Z: 'ℤ' }
/** Accents stand alone in MathML and are combined with a letter in Word. */
const ACCENTS: Record<string, string> = {
  '\u0300': '`', '\u0301': '´', '\u0302': '^', '\u0303': '~', '\u0304': '¯', '\u0305': '¯', '\u0306': '˘', '\u0307': '˙', '\u0308': '¨', '\u030c': 'ˇ', '\u20d6': '←', '\u20d7': '→', '\u20e1': '↔',
}

function letters(run: Element): HElement[] {
  const props = kid(run, 'rPr')
  const look = (name: string) => [...(kid(props, name)?.attributes ?? [])].find((a) => a.localName === 'val')?.value
  const text = kids(run, 't').map((t) => t.textContent).join('')
  if (kid(props, 'nor')) return [el('mtext', [text.replace(/ /g, '\u00a0')])]
  const style = look('sty')
  const bold: Record<string, string> = style === 'b' || style === 'bi' ? { style: 'font-weight:bold' } : {}
  const upright = style === 'p' || style === 'b'
  // "&" only says where the lines of a group of equations meet
  return (text.replace(/&/g, '').match(/\d+(?:[.,]\d+)*|\p{L}\p{M}*(?:(?<=[A-Za-z])[A-Za-z]+)?|\s+|[^\d\p{L}\s]/gu) ?? []).flatMap((part) => {
    if (/^\d/.test(part)) return el('mn', [part], bold)
    if (/^\s/.test(part)) return el('mtext', [part.replace(/ /g, '\u00a0')])
    if (!/^\p{L}/u.test(part)) return op(part, bold)
    if (look('scr') === 'double-struck') return el('mi', [part.replace(/[A-Z]/g, (c) => OPENWORK[c] ?? String.fromCodePoint(0x1d538 + c.charCodeAt(0) - 65))])
    return upright ? el('mi', [part], { mathvariant: 'normal', ...bold }) : Array.from(part.match(/\p{L}\p{M}*/gu)!, (letter) => el('mi', [letter], bold))
  })
}

const row = (node: Element | undefined): HElement => el('mrow', node ? inside(node) : [])
const inside = (node: Element): HElement[] => kids(node).flatMap(draw)

function draw(node: Element): HElement[] {
  const part = (name: string) => row(kid(node, name))
  const has = (name: string) => (kid(node, name)?.children.length ?? 0) > 0
  switch (node.localName) {
    case 'r':
      return letters(node)
    case 'f':
      if (said(node, 'type') === 'lin') return [part('num'), op('/'), part('den')]
      return [el('mfrac', [part('num'), part('den')], said(node, 'type') === 'noBar' ? { linethickness: '0' } : {})]
    case 'rad':
      return [has('deg') && !yes(said(node, 'degHide')) ? el('mroot', [part('e'), part('deg')]) : el('msqrt', [part('e')])]
    case 'sSup':
      return [el('msup', [part('e'), part('sup')])]
    case 'sSub':
      return [el('msub', [part('e'), part('sub')])]
    case 'sSubSup':
      return [el('msubsup', [part('e'), part('sub'), part('sup')])]
    case 'sPre':
      return [el('mmultiscripts', [part('e'), el('mprescripts', []), part('sub'), part('sup')])]
    case 'nary': {
      const sign = said(node, 'chr') ?? '∫'
      const below = has('sub') && !yes(said(node, 'subHide'))
      const above = has('sup') && !yes(said(node, 'supHide'))
      const beside = (said(node, 'limLoc') ?? (/[∫∬∭∮∯∰]/.test(sign) ? 'subSup' : 'undOvr')) === 'subSup'
      const limits = [op(sign), ...(below ? [part('sub')] : []), ...(above ? [part('sup')] : [])]
      const name = below && above ? (beside ? 'msubsup' : 'munderover') : below ? (beside ? 'msub' : 'munder') : beside ? 'msup' : 'mover'
      return [below || above ? el(name, limits) : limits[0], part('e')]
    }
    case 'd': {
      const parts = kids(node, 'e').flatMap((e, i) => [...(i ? [op(said(node, 'sepChr') ?? '|')] : []), row(e)])
      const bracket = (sign: string) => (sign ? [op(sign, { stretchy: 'true' })] : [])
      return [el('mrow', [...bracket(said(node, 'begChr') ?? '('), ...parts, ...bracket(said(node, 'endChr') ?? ')')])]
    }
    case 'func':
      return [part('fName'), op('\u2061'), part('e')]
    case 'limLow':
      return [el('munder', [part('e'), part('lim')])]
    case 'limUpp':
      return [el('mover', [part('e'), part('lim')])]
    case 'acc': {
      const sign = said(node, 'chr') ?? '\u0302'
      return [el('mover', [part('e'), op(ACCENTS[sign] ?? sign)], { accent: 'true' })]
    }
    case 'bar':
      return [said(node, 'pos') === 'top' ? el('mover', [part('e'), op('¯', { stretchy: 'true' })], { accent: 'true' }) : el('munder', [part('e'), op('_', { stretchy: 'true' })])]
    case 'groupChr':
      return [el(said(node, 'pos') === 'top' ? 'mover' : 'munder', [part('e'), op(said(node, 'chr') ?? '⏟', { stretchy: 'true' })])]
    case 'borderBox': {
      const plain = yes(said(node, 'hideTop')) && yes(said(node, 'hideBot'))
      return [el('mrow', [part('e')], { style: plain ? 'text-decoration:line-through' : 'border:1px solid;padding:.1em .2em' })]
    }
    case 'eqArr':
      return [el('mtable', kids(node, 'e').map((e) => el('mtr', [el('mtd', [row(e)])])))]
    case 'm': {
      const sides = kids(kid(kid(node, 'mPr'), 'mcs')).map((mc) => [...(kid(kid(mc, 'mcPr'), 'mcJc')?.attributes ?? [])].find((a) => a.localName === 'val')?.value)
      const cell = (e: Element, i: number) => el('mtd', [row(e)], sides[i] === 'left' || sides[i] === 'right' ? { style: `text-align:${sides[i]}` } : {})
      return [el('mtable', kids(node, 'mr').map((mr) => el('mtr', kids(mr, 'e').map(cell))))]
    }
    default:
      return /Pr$/.test(node.localName) ? [] : inside(node)
  }
}

/** `node`: an `m:oMath` or, for a formula in a line of its own, the `m:oMathPara` around it. */
export function mathOf(node: Element): HElement[] {
  const alone = node.localName === 'oMathPara'
  return (alone ? kids(node, 'oMath') : [node]).map((math) => el('math', inside(math), alone ? { display: 'block' } : {}))
}
