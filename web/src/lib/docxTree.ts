import type { HElement } from 'docx-preview'
import { mathOf } from './docxMath'
import { isSymbolFont, realSymbols } from './docxSymbols'

/* What docx-preview reads from a Word file but does not draw, or draws wrongly, is put right here, in its own tree and
   before it draws: page breaks, tab stops, page numbers, symbols, the fonts of numbers. Places that need a measured
   page become elements of their own (w-tab, w-page, w-note, w-section); docxLayout.ts fills them in the frame. */

export interface Element {
  type: string
  children?: Element[]
  /** docx-preview hands a text to `h`, so an element in its place is drawn as that element. */
  text?: string | HElement
  cssStyle?: Record<string, string>
  className?: string
  styleName?: string
  verticalAlign?: string
  break?: string
  font?: string
  char?: number
  charType?: string
  fieldRun?: boolean
  numbering?: { id: string; level: number } | null
  sectionProps?: Section
  isHeader?: boolean | null
  /** Of the end of the paragraph. */
  runProps?: { fontSize?: string; color?: string }
}
interface Properties {
  tabs?: { position: string; style: string; leader: string | null }[]
  numbering?: Element['numbering']
  keepNext?: boolean
  keepLines?: boolean
  pageBreakBefore?: boolean
  outlineLevel?: number
}
export interface Section {
  type?: string
  titlePage?: boolean
  pageNumber?: { format: string | null; start: number | null }
  headerRefs?: Ref[]
  footerRefs?: Ref[]
}
interface Ref {
  id: string
  type: string
}
interface Style {
  id: string | null
  target: string | null
  basedOn: string | null
  isDefault?: boolean
  styles: { target: string | null; values: Record<string, string> }[]
  paragraphProps?: Properties
}
interface Level {
  level: number
  format?: string
  levelText?: string
  pStyle: Record<string, string>
  rStyle: Record<string, string>
}
interface Part {
  _documentParser?: unknown
  _xmlDocument?: Document
  parseXml(root: globalThis.Element): void
  rootElement?: Element
}
export interface WordFile {
  parts: Part[]
  documentPart: { body: { children: Element[]; props: Section } }
  stylesPart?: { styles: Style[] }
  numberingPart?: { domNumberings: Level[] }
  footnotesPart?: { notes: Element[] }
  endnotesPart?: { notes: Element[] }
  themePart?: { theme?: { fontScheme?: { minorFont?: { latinTypeface?: string } } } }
  settingsPart?: { settings?: { defaultTabStop?: string; evenAndOddHeaders?: boolean } }
  /** Its formulas, drawn; a symbol of the "font" `math-<n>` stands in the place of each. */
  formulas?: HElement[][]
  /** Where a picture lies in the file. */
  getPathById(part: unknown, id: string): string | null
  /** These three unpack their data anew for every place that uses it. */
  loadDocumentImage(id: string, part?: unknown): Promise<string | null>
  loadNumberingImage(id: string): Promise<string | null>
  loadFont(id: string, key: string): Promise<string | null>
}

const PAGE_FIELD = /^\s*(PAGE|NUMPAGES|SECTIONPAGES)\b/i
/** "No space between paragraphs of the same style", which docx-preview has no name for. */
const TIGHT = 99

/** Rewrites what docx-preview's reader passes over into something it knows, and reads those parts again. */
export function readAgain(file: WordFile) {
  for (const part of file.parts) {
    const xml = part._xmlDocument
    if (!part._documentParser || !xml) continue
    const W = xml.documentElement.namespaceURI
    const all = (name: string) => [...xml.getElementsByTagNameNS(W, name)]
    const make = (name: string, attrs: Record<string, string> = {}) => {
      const el = xml.createElementNS(W, `w:${name}`)
      for (const [key, value] of Object.entries(attrs)) el.setAttributeNS(W, `w:${key}`, value)
      return el
    }
    const run = (child: Node) => {
      const r = make('r')
      r.append(child)
      return r
    }
    const char = (type: string) => run(make('fldChar', { fldCharType: type }))
    const fields = all('fldSimple')
    for (const field of fields) {
      const code = make('instrText')
      code.textContent = field.getAttributeNS(W, 'instr')
      field.replaceWith(char('begin'), run(code), char('separate'), ...field.childNodes, char('end'))
    }
    const stops = all('ptab')
    for (const stop of stops) stop.replaceWith(make('sym', { font: `ptab-${stop.getAttributeNS(W, 'alignment')}-${stop.getAttributeNS(W, 'leader')}`, char: '0' }))
    const formulas = ['oMathPara', 'oMath'].flatMap((name) => [...xml.getElementsByTagNameNS('*', name)]).filter((el) => !el.parentElement?.closest('oMathPara,oMath'))
    for (const formula of formulas) {
      const at = (file.formulas ??= []).push(mathOf(formula)) - 1
      formula.replaceWith(run(make('sym', { font: `math-${at}`, char: '0' })))
    }
    const tight = all('contextualSpacing').filter((el) => !/^(0|false|off)$/.test(el.getAttributeNS(W, 'val') ?? ''))
    for (const el of tight) el.replaceWith(make('outlineLvl', { val: `${TIGHT}` }))
    // the font of the paragraph's end is also that of its number, and is read only as a property of the paragraph
    const fonts = all('numPr').flatMap((el) => [...(el.parentElement?.children ?? [])].filter((c) => c.localName === 'rPr' && el.parentElement!.localName === 'pPr').flatMap((c) => [...c.children].filter((f) => f.localName === 'rFonts')))
    for (const font of fonts) font.parentElement!.parentElement!.append(font.cloneNode())
    if (fields.length || stops.length || formulas.length || tight.length || fonts.length) part.parseXml(xml.documentElement)
  }
}

const mark = (tagName: string, props: Omit<HElement, 'tagName'> = {}): Element => ({ type: 'text', text: { tagName, ...props } })
const tabStop = (className: string, title: string) => mark('w-tab', { className, title, children: ['\t'] })
const pageBreak = (): Element => ({ type: 'run', children: [{ type: 'break', break: 'page' }] })
const shown = (el: Element): boolean => (el.type === 'text' ? el.text !== '' : /^(drawing|vmlPicture|symbol|tab|mmlMath|footnoteReference|endnoteReference)/.test(el.type) || (el.children ?? []).some(shown))
const has = (el: Element, kind: string): boolean => el.break === kind || (el.children ?? []).some((c) => has(c, kind))
/** The hanging indent is the room of the number: the text of a list item starts where its next lines start. */
const hang = (style?: Record<string, string>) => {
  const indent = style?.['text-indent']
  if (indent) style['--hang'] = indent.startsWith('-') ? indent.slice(1) : '0pt'
}

/**
 * Word counts lines in heights of the font, docx-preview in sizes of the letters, which are a fifth smaller. And
 * "at least" is a limit, not something to add.
 */
const spacing = (style: Record<string, string> | undefined, natural: number) => {
  const line = style?.['line-height']
  if (!line) return
  const least = /^calc\(100% \+ ([\d.]+pt)\)$/.exec(line)
  if (least) style['line-height'] = `max(${least[1]},${natural}em)`
  else if (/^[\d.]+$/.test(line)) style['line-height'] = (Number(line) * natural).toFixed(3)
}

export interface Prepared {
  css: string
  sections: Section[]
  /** The file says where its pages end. */
  saved: boolean
}

export function prepare(file: WordFile): Prepared {
  const styles = file.stylesPart?.styles ?? []
  const byId = new Map(styles.map((s) => [s.id, s]))
  /** The paragraph itself, then its style and what that is based on. */
  const chain = (p: Element): Properties[] => {
    const list = [p as Properties]
    const seen = new Set<Style>()
    let style = p.styleName ? byId.get(p.styleName) : styles.find((s) => s.target === 'p' && s.isDefault)
    while (style && !seen.has(style)) {
      seen.add(style)
      list.push(style.paragraphProps ?? {})
      style = style.basedOn ? byId.get(style.basedOn) : undefined
    }
    return list
  }
  const get = <K extends keyof Properties>(p: Element, key: K): Properties[K] => chain(p).find((props) => props[key] != null)?.[key]

  const usual = [styles.find((s) => s.target === 'p' && s.isDefault), styles.find((s) => s.target === null)]
    .map((s) => s?.styles.find((x) => x.target === 'span')?.values['font-family']).find(Boolean) ?? ''
  const natural = /calibri|carlito/i.test(usual.startsWith('var(') || !usual ? (file.themePart?.theme?.fontScheme?.minorFont?.latinTypeface ?? '') : usual) ? 1.22 : 1.15

  // The font of a style belongs to the paragraph, not to each piece of text in it: the number in front has it too then,
  // and the style "Normal" wins over the defaults of the file.
  for (const style of styles) {
    const text = style.styles.find((s) => s.target === 'span')
    const whole = style.target === null ? null : style.target === 'p' ? 'p' : style.target === 'table' ? 'td' : undefined
    if (text && whole !== undefined) {
      const moved = Object.entries(text.values).filter(([key]) => /^(font-(family|size|weight|style|variant)|color|text-transform)$/.test(key))
      for (const [key] of moved) delete text.values[key]
      const own = style.styles.find((s) => s.target === whole)
      if (own) Object.assign(own.values, Object.fromEntries(moved))
      else style.styles.push({ target: whole, values: Object.fromEntries(moved) })
    }
    for (const s of style.styles) {
      hang(s.values)
      spacing(s.values, natural)
    }
  }

  for (const level of file.numberingPart?.domNumberings ?? []) {
    hang(level.pStyle)
    spacing(level.pStyle, natural)
    if (level.levelText == null) continue
    const real = level.format === 'bullet' ? realSymbols(level.levelText, level.rStyle['font-family'] ?? '') : null
    if (real !== null && real !== level.levelText) {
      level.levelText = real
      delete level.rStyle['font-family']
    }
    level.levelText = level.levelText.replace(/["\\]/g, '\\$&')
  }

  const looks = new Map<string, string>()
  const fields: { code: string; result: boolean; placed: boolean }[] = []
  const walkRun = (run: Element, tabs: string) => {
    const font = run.cssStyle?.['font-family'] ?? ''
    const line = run.cssStyle?.['text-decoration']?.startsWith('underline') ? 'line' : ''
    const kept: Element[] = []
    let real = isSymbolFont(font)
    for (const c of run.children ?? []) {
      const field = fields.find((f) => PAGE_FIELD.test(f.code))
      const number = () => {
        if (field && !field.placed) kept.push(mark('w-page', { className: PAGE_FIELD.exec(field.code)![1].toUpperCase() }))
        if (field) field.placed = true
      }
      if (c.type === 'complexField') {
        if (c.charType === 'begin') fields.push({ code: '', result: false, placed: false })
        else if (c.charType === 'separate' && fields.length) fields.at(-1)!.result = true
        else if (c.charType === 'end') {
          const last = fields.pop()
          if (last === field && fields.every((f) => f.result)) number()
        }
      } else if (c.type === 'instruction') {
        if (fields.length) fields.at(-1)!.code += c.text as string
      } else if (fields.some((f) => !f.result)) continue
      else if (field) number()
      else if (c.type === 'tab') kept.push(tabStop(line, tabs))
      else if (c.type === 'symbol') {
        const [kind, at, leader] = (c.font ?? '').split('-')
        const text = realSymbols(String.fromCharCode(c.char ?? 0), c.font ?? '')
        if (kind === 'ptab') kept.push(tabStop(line, `${at === 'center' ? 50 : at === 'right' ? 100 : 0}% ${at} ${leader}`))
        else if (kind === 'math') kept.push(...(file.formulas?.[Number(at)] ?? []).map((text): Element => ({ type: 'text', text })))
        else kept.push(text === null ? c : { type: 'text', text })
      } else if (c.type === 'text') {
        const text = realSymbols(c.text as string, font)
        real &&= text !== null
        kept.push(text === null ? c : { ...c, text })
      } else if (c.type === 'footnoteReference') {
        // docx-preview would raise it twice, and count it twice
        delete run.verticalAlign
        kept.push(mark('w-note'), c)
      } else if (c.type === 'noBreakHyphen') kept.push({ type: 'text', text: '\u2011' })
      else kept.push(c)
    }
    if (real) delete run.cssStyle!['font-family']
    run.children = kept
    run.fieldRun = false
  }
  const walk = (el: Element, tabs = '') => {
    if (el.type === 'paragraph') {
      const stops = new Map<number, string>()
      for (const props of chain(el).reverse())
        for (const t of props.tabs ?? []) {
          const at = parseFloat(t.position)
          if (t.style === 'clear') stops.delete(at)
          else if (t.style !== 'bar' && at >= 0) stops.set(at, `${at} ${t.style} ${t.leader}`)
        }
      tabs = [...stops.values()].join(';')
      hang(el.cssStyle)
      spacing(el.cssStyle, natural)
      const add = (name: string) => { el.className = `${el.className ?? ''} ${name}`.trim() }
      if (get(el, 'keepNext')) add('docx-keep')
      if (get(el, 'keepLines')) add('docx-lines')
      if (get(el, 'numbering')) {
        const font = el.cssStyle?.['font-family']
        delete el.cssStyle?.['font-family']
        const { fontSize, color } = el.runProps ?? {}
        const look = [font && `font-family:${font}`, fontSize && `font-size:${fontSize}`, /^[\da-f]{6}$/i.test(color ?? '') && `color:#${color}`].filter(Boolean).join(';')
        if (look) {
          if (!looks.has(look)) looks.set(look, `docx-look-${looks.size}`)
          add(looks.get(look)!)
        }
      }
    }
    if (el.type === 'run') walkRun(el, tabs)
    if (el.type === 'row') {
      if (el.isHeader !== undefined) el.className = `${el.className ?? ''} docx-head`.trim()
      if (has(el, 'lastRenderedPageBreak')) el.className = `${el.className ?? ''} docx-ends`.trim()
    }
    const children = el.children ?? []
    children.forEach((c, i) => {
      const next = children[i + 1]
      if (c.type === 'paragraph' && next?.type === 'paragraph' && c.styleName === next.styleName) {
        if (get(c, 'outlineLevel') === TIGHT) (c.cssStyle ??= {})['margin-bottom'] = '0'
        if (get(next, 'outlineLevel') === TIGHT) (next.cssStyle ??= {})['margin-top'] = '0'
      }
      walk(c, tabs)
    })
    // a field that never comes to its result must not take the rest of the file with it
    if (el.type === 'paragraph') fields.splice(0, fields.length, ...fields.filter((f) => f.result))
  }
  const body = file.documentPart.body
  const roots = [body as unknown as Element, ...file.parts.flatMap((p) => p.rootElement ?? []), ...(file.footnotesPart?.notes ?? []), ...(file.endnotesPart?.notes ?? [])]
  for (const root of roots) {
    fields.length = 0
    walk(root)
  }

  // Page breaks, one way of saying it for all: a hidden paragraph with nothing but the break. docx-preview sees only
  // the first break of a paragraph, makes an empty page of "break here" next to "a page ended here", and starts a new
  // section on the same page.
  const sections = [...body.children.flatMap((p) => p.sectionProps ?? []), body.props]
  const saved = has(body as unknown as Element, 'lastRenderedPageBreak')
  const out: Element[] = [mark('w-section')]
  let section = 0
  let top = true
  const end = () => {
    out.push({ type: 'paragraph', cssStyle: { display: 'none' }, children: [pageBreak()] })
    top = true
  }
  body.children.forEach((p, index) => {
    if (p.type !== 'paragraph') {
      out.push(p)
      top = false
      return
    }
    if (get(p, 'pageBreakBefore') && index && !top) end()
    let piece: Element = { ...p, children: [], sectionProps: undefined }
    let visible = false
    const next = (tail: Element | null) => {
      if (visible) {
        out.push(piece)
        piece = { ...piece, children: [], className: `${piece.className ?? ''} docx-rest`.trim() }
      }
      visible = false
      if (tail) piece.children!.push(tail)
    }
    for (const run of p.children ?? []) {
      if (run.type !== 'run') {
        piece.children!.push(run)
        if (shown(run)) visible = !(top = false)
        continue
      }
      let part: Element = { ...run, children: [] }
      piece.children!.push(part)
      for (const c of run.children ?? []) {
        if (c.break === 'page' || (c.break === 'lastRenderedPageBreak' && !top)) {
          part = { ...run, children: [] }
          next(part)
          end()
        } else if (c.break !== 'lastRenderedPageBreak') {
          part.children!.push(c)
          if (shown(c)) visible = !(top = false)
        }
      }
    }
    const rest = piece.className?.includes('docx-rest') || (p.children ?? []).some((r) => has(r, 'page'))
    if (visible || !rest || p.sectionProps) out.push(piece)
    if (!p.sectionProps) return
    piece.sectionProps = p.sectionProps
    if (sections[++section].type !== 'continuous') {
      piece.children!.push(pageBreak())
      top = true
    }
    out.push(mark('w-section'))
  })
  body.children = out
  for (const props of [...styles.map((s) => s.paragraphProps), ...(out as Properties[])]) if (props?.pageBreakBefore) props.pageBreakBefore = false

  return { css: `section.docx{line-height:${natural}}` + [...looks].map(([look, name]) => `p.${name}::before{${look}}`).join(''), sections, saved }
}

/** A body that draws nothing but the headers and footers of each section: of its first, an even and any other page. */
/** A section takes over each kind of header and footer it does not name itself from the one before. */
export function inheritHeaders(sections: Section[]) {
  for (const key of ['headerRefs', 'footerRefs'] as const) {
    let known: Ref[] = []
    for (const s of sections) {
      const own = s[key] ?? []
      s[key] = known = [...own, ...known.filter((ref) => !own.some((o) => o.type === ref.type))]
    }
  }
}

export function headersOnly(file: WordFile, sections: Section[]) {
  file.documentPart.body.children = sections.flatMap((props) => [0, 1, 2, 3].map((i): Element => ({ type: 'paragraph', children: [pageBreak()], sectionProps: i === 3 ? props : undefined })))
}
