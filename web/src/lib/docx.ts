import { parseAsync, renderDocument, type HElement } from 'docx-preview'
import JSZip from 'jszip'
import { cleanCss, cleanElement, frameDocument } from './documentFrame'
import { LAYOUT_CSS, LIMITS, layOut, type Variant } from './docxLayout'
import { headersOnly, inheritHeaders, prepare, readAgain, type Section, type WordFile } from './docxTree'

/* Only DocumentFrame.tsx imports this file, on demand: docx-preview loads with the first Word file somebody opens. */

const NS = { html: 'http://www.w3.org/1999/xhtml', svg: 'http://www.w3.org/2000/svg', math: 'http://www.w3.org/1998/Math/MathML' }

/** Pages on the ground of the panel instead of the library's own grey box. */
const CSS = `.docx-wrapper{background:none;display:flex;flex-direction:column;align-items:center;gap:16px;width:max-content;min-width:100%;box-sizing:border-box;padding:16px}
.docx-wrapper>section.docx{flex:none;margin:0;background:#fff;box-shadow:0 1px 4px rgba(28,28,30,.22)}
${LAYOUT_CSS}`
/** The styles of a Word file without its fonts: the longest ones seen are far below. */
const MOST_CSS = 4_000_000
/** docx-preview takes minutes over one endless attribute. Only `gfxdata`, a copy of a drawing it does not read, may be long. */
const ENDLESS = /(?<!gfxdata)=\s*(?:"[^"<]{20000}|'[^'<]{20000})/

/* Word's usual font is on few computers without Office. Arial, drawn narrower, takes nearly the same room, so lines
   break where they do in Word (Carlito, which many Linux systems have, takes exactly the same). */
const FACES = [['normal', 'normal', ''], ['bold', 'normal', ' Bold'], ['normal', 'italic', ' Italic'], ['bold', 'italic', ' Bold Italic']]
  .map(([weight, style, name]) => `@font-face{font-family:'Like Calibri';font-weight:${weight};font-style:${style};src:local('Arial${name}'),local('Liberation Sans${name}');size-adjust:91%}`)
  .join('')

/** A font of the same kind behind every font the file names: without one the browser takes its own, mostly Times. */
export function withFallback(css: string): string {
  return css.replace(/(font-family|--docx-\w+-font)(\s*:\s*)([^;}]+)/gi, (all, key: string, colon: string, fonts: string) => {
    if (fonts.startsWith('var(')) return all
    const like = /courier|consolas|mono|menlo/i.test(fonts) ? 'monospace'
      : /calibri/i.test(fonts) ? "Carlito,'Like Calibri',sans-serif"
      : /times|georgia|cambria|garamond|book|palat|century|roman|didot|baskerville|(?<!sans[ -])serif/i.test(fonts) ? 'serif'
      : 'Arial,sans-serif'
    return `${key}${colon}${fonts.trim()},${like}`
  })
}

/** A font that is part of the file. Studio's own CSP allows no `data:` fonts, so the frame gets them as bytes. */
export interface FrameFont {
  family: string
  weight: string
  style: string
  bytes: ArrayBuffer
}

/** Takes the `@font-face` rules out of the styles. */
export function takeFonts(css: string): { css: string; fonts: FrameFont[] } {
  const fonts: FrameFont[] = []
  const rest = css.replace(/@font-face\s*\{([^{}]*)\}/g, (_, rule: string) => {
    const family = /font-family:\s*['"]?([^;'"]+)/.exec(rule)?.[1].trim()
    const data = /url\(data:[^,()]*;base64,([A-Za-z0-9+/=]+)\)/.exec(rule)?.[1]
    if (family && data)
      fonts.push({
        family,
        weight: /font-weight:\s*bold/.test(rule) ? 'bold' : 'normal',
        style: /font-style:\s*italic/.test(rule) ? 'italic' : 'normal',
        bytes: Uint8Array.from(atob(data), (c) => c.charCodeAt(0)).buffer,
      })
    return ''
  })
  return { css: rest, fonts }
}

async function checkSize(bytes: ArrayBuffer) {
  const zip = await JSZip.loadAsync(bytes)
  for (const part of zip.file(/\.(xml|rels)$/i)) if (ENDLESS.test(await part.async('string'))) throw new Error('Not a Word file: endless attribute')
}

/**
 * docx-preview unpacks a picture again for every place that shows it, so a tiny file could fill the memory. Here each
 * is loaded once, one after the other, and its places get a short stand-in. `show` puts the pictures there when the
 * pages are done: headers repeat on every page, and only then is it known how often. Returns how many are left out.
 */
function limitData(file: WordFile, inert: Document) {
  let lost = 0
  /** Nothing more is unpacked once the limit is reached. */
  const upTo = <A extends unknown[]>(most: number, load: (...args: A) => Promise<string | null>, over = () => {}) => async (...args: A) => {
    const data = most > 0 ? await load(...args) : null
    most -= data?.length ?? 0
    if (most > 0) return data
    over()
    return null
  }

  const pictures = new Map<string, string>()
  const known = new Map<string, Promise<string | null>>()
  const picture = upTo(LIMITS.pictures, file.loadDocumentImage.bind(file))
  let before: Promise<unknown> = Promise.resolve()
  file.loadDocumentImage = async (id, part) => {
    const path = file.getPathById(part ?? file.documentPart, id)
    if (!path) return null
    let one = known.get(path)
    if (!one) {
      one = before.then(async () => {
        const data = await picture(id, part)
        const probe = inert.createElement('img')
        probe.setAttribute('src', data?.slice(0, 100) ?? '')
        if (!data || cleanElement(probe)) return null
        const standIn = `data:image/svg+xml;base64,${btoa(`<svg xmlns="${NS.svg}"><!--${pictures.size}--></svg>`)}`
        pictures.set(standIn, data)
        return standIn
      })
      before = one.catch(() => null)
      known.set(path, one)
    }
    return one
  }

  file.loadNumberingImage = upTo(LIMITS.bullets, file.loadNumberingImage.bind(file), () => { lost++ })
  file.loadFont = upTo(LIMITS.fonts, file.loadFont.bind(file))

  const show = (doc: Document) => {
    let room = LIMITS.shown
    for (const el of doc.querySelectorAll('img,image'))
      for (const name of ['src', 'href']) {
        const data = pictures.get(el.getAttribute(name) ?? '')
        if (!data) continue
        if (data.length <= room) {
          room -= data.length
          el.setAttribute(name, data)
        } else {
          el.removeAttribute(name)
          lost++
        }
      }
    return lost
  }
  return show
}

export interface WordPage {
  html: string
  fonts: FrameFont[]
  /** Pictures no browser can draw. */
  lost: number
  /** Puts the pages into the loaded frame, where they are measured. Returns how many pictures were too much. */
  fill: (doc: Document) => Promise<number>
}

/** A Word file for a sealed frame. The nodes go into it as they are: as text, HTML would close a paragraph before every picture in it. */
export async function docxFrame(bytes: ArrayBuffer): Promise<WordPage> {
  // elements of a document that is never shown: nothing in them loads or runs while the file is read
  const inert = document.implementation.createHTMLDocument('')
  let nodes = 0
  const h = (elem: HElement | Node | string): Node => {
    if (elem instanceof Node) return elem
    if (++nodes > LIMITS.nodes) throw new Error('Word file with too many elements')
    if (typeof elem === 'string') return inert.createTextNode(elem)
    const { ns, tagName, className, style, children, ...props } = elem
    if (tagName === '#comment') return inert.createComment('')
    const node = tagName === '#fragment' ? inert.createDocumentFragment() : inert.createElementNS(ns ?? NS.html, tagName)
    if (node instanceof Element) {
      if (className) node.setAttribute('class', className)
      if (typeof style === 'string') node.setAttribute('style', style)
      else if (style) {
        Object.assign((node as HTMLElement).style, style)
        if (style['--hang']) (node as HTMLElement).style.setProperty('--hang', style['--hang'])
      }
      for (const [key, value] of Object.entries(props)) {
        if (value === undefined) continue
        if (ns === NS.math) node.setAttribute(key, String(value))
        else (node as unknown as Record<string, unknown>)[key] = value
      }
    }
    for (const child of children ?? []) node.appendChild(h(child))
    return node
  }
  await checkSize(bytes)
  const options = { h, useBase64URL: true, renderAltChunks: false, ignoreLastRenderedPageBreak: false, trimXmlDeclaration: false, keepOrigin: true }
  const file = (await parseAsync(bytes, options)) as WordFile
  const showPictures = limitData(file, inert)
  readAgain(file)
  const { css: looks, sections, saved } = prepare(file)
  inheritHeaders(sections)
  const box = inert.createElement('div')
  box.append(...(await renderDocument(file, options)))
  const settings = file.settingsPart?.settings
  const evenAndOdd = settings?.evenAndOddHeaders ?? false
  const spare = inert.createElement('div')
  if (evenAndOdd || sections.some((s) => s.titlePage)) {
    headersOnly(file, sections)
    spare.append(...(await renderDocument(file, { ...options, ignoreFonts: true })))
  }
  const lost = cleanElement(box)
  cleanElement(spare)
  const styles = [...box.querySelectorAll('style')].map((s) => {
    s.remove()
    return s.textContent
  })
  const { css, fonts } = takeFonts([cleanCss(looks), ...styles].join('\n'))
  for (const root of [box, spare]) for (const el of root.querySelectorAll('[style*="font-family"]')) el.setAttribute('style', withFallback(el.getAttribute('style')!))
  const short = css.length > MOST_CSS ? css.slice(0, css.lastIndexOf('}', MOST_CSS) + 1) : css

  const pages = [...spare.querySelectorAll('section.docx')]
  // the library shows the usual header where a first or even page has none of its own; Word leaves it empty there
  const variant = (at: number, type: string): Variant => {
    const s = sections[Math.floor(at / 4)]
    const own = (refs: Section['headerRefs'], name: string) => (refs?.some((r) => r.type === type) && pages[at]?.querySelector<HTMLElement>(`:scope>${name}`)) || undefined
    return { header: own(s.headerRefs, 'header'), footer: own(s.footerRefs, 'footer') }
  }
  const plan = {
    sections: sections.map((s, i) => ({ ...s, variants: pages.length ? { first: variant(4 * i, 'first'), even: variant(4 * i + 1, 'even'), other: variant(4 * i + 2, 'default') } : undefined })),
    evenAndOdd,
    saved,
    tab: parseFloat(settings?.defaultTabStop ?? '') || 36,
  }
  const fill = async (doc: Document) => {
    // the library has measured drawings here, where they have no size
    for (const root of [box, spare]) for (const name of ['width', 'height']) for (const svg of root.querySelectorAll(`svg[${name}="0"]`)) svg.removeAttribute(name)
    doc.body.replaceChildren(...doc.importNode(box, true).childNodes)
    // the first layout names the fonts that are needed; a hidden window may never load them
    void doc.body.offsetHeight
    await Promise.race([doc.fonts?.ready, new Promise((late) => setTimeout(late, 3000))])
    await layOut(doc.body, plan)
    return showPictures(doc)
  }
  return { html: frameDocument('', FACES + withFallback(short) + CSS), fonts, lost, fill }
}
