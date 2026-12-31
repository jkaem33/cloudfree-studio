// @vitest-environment jsdom
import JSZip from 'jszip'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { docxFrame } from './docx'
import { fitPages } from './docxFit'
import { LIMITS, layOut, pageNumber, tabWidths } from './docxLayout'
import { realSymbols } from './docxSymbols'

const W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" xmlns:v="urn:schemas-microsoft-com:vml"'
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
const rels = (inner: string) => `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${inner}</Relationships>`
const run = (text: string, props = '') => `<w:r><w:rPr>${props}</w:rPr><w:t xml:space="preserve">${text}</w:t></w:r>`
const p = (inner: string, props = '') => `<w:p><w:pPr>${props}</w:pPr>${inner}</w:p>`
const PICTURE = '<w:r><w:drawing><wp:inline><wp:extent cx="127000" cy="127000"/><a:graphic><a:graphicData><pic:pic><pic:blipFill><a:blip r:embed="pic"/></pic:blipFill><pic:spPr/></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>'
const field = (code: string) => `<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> ${code} </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>${run('1')}<w:r><w:fldChar w:fldCharType="end"/></w:r>`

/** A Word file from its parts; `styles`, `numbering`, `header1`, … are linked by their names. */
async function word(body: string, parts: Record<string, string> = {}, links = '') {
  const zip = new JSZip()
  zip.file('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/></Types>')
  zip.file('_rels/.rels', rels(`<Relationship Id="r1" Type="${REL}/officeDocument" Target="word/document.xml"/>`))
  zip.file('word/_rels/document.xml.rels', rels(`${links}<Relationship Id="pic" Type="${REL}/image" Target="media/a.png"/>${Object.keys(parts).map((name) => `<Relationship Id="${name}" Type="${REL}/${name.replace(/\d/, '')}" Target="${name}.xml"/>`).join('')}`))
  zip.file('word/media/a.png', new Uint8Array([1, 2, 3]))
  const tags: Record<string, string> = { header: 'hdr', footer: 'ftr' }
  for (const [name, xml] of Object.entries(parts)) {
    const tag = tags[name.replace(/\d/, '')] ?? name
    zip.file(`word/${name}.xml`, `<w:${tag} ${W}>${xml}</w:${tag}>`)
  }
  zip.file('word/document.xml', `<w:document ${W}><w:body>${body}</w:body></w:document>`)
  return zip.generateAsync({ type: 'arraybuffer' })
}

/** What the frame holds in the end. Without a browser everything has the size 0, so no page is cut here. */
async function drawn(bytes: ArrayBuffer) {
  const page = await docxFrame(bytes)
  const doc = new DOMParser().parseFromString(page.html, 'text/html')
  await page.fill(doc)
  return { ...page, doc, css: doc.querySelector('style')!.textContent }
}
const sections = (doc: Document) => [...doc.querySelectorAll('section.docx')].map((s) => s.textContent)

// jsdom measures nothing. A text here has as many lines as the `lines` of its paragraph says, else none.
beforeEach(() => {
  Object.assign(SVGElement.prototype, { getBBox: () => new DOMRect() })
  Object.assign(Range.prototype, {
    getBoundingClientRect: () => new DOMRect(),
    getClientRects(this: Range) {
      const text = this.startContainer.nodeType === 3 ? this.startContainer : this.startContainer.childNodes[this.startOffset]
      const p = text?.parentElement
      const count = Number(p?.getAttribute('lines') ?? 0)
      if (!p || !count) return []
      const { top, height } = p.getBoundingClientRect()
      const line = (i: number) => new DOMRect(0, top + (i * height) / count, 10, height / count)
      const whole = this.startContainer !== text
      return whole ? Array.from({ length: count }, (_, i) => line(i)) : [line(Math.floor((this.startOffset * count) / text.textContent!.length))]
    },
  })
})
const limits = { ...LIMITS }
afterEach(() => {
  vi.restoreAllMocks()
  Object.assign(LIMITS, limits)
})

it('draws a hostile link and font name as inert HTML', async () => {
  const { html, doc, lost } = await drawn(await word(
    `${p(`${run('&lt;b&gt;Plain&lt;/b&gt;', '<w:b/>')}<w:hyperlink r:id="r1">${run('Link')}</w:hyperlink>`, '<w:pStyle w:val="X"/>')}<w:sectPr/>`,
    { styles: '<w:style w:type="paragraph" w:styleId="X"><w:name w:val="X"/><w:rPr><w:rFonts w:ascii="&lt;/style&gt;&lt;script&gt;alert(1)&lt;/script&gt;"/></w:rPr></w:style>' },
    `<Relationship Id="r1" Type="${REL}/hyperlink" Target="javascript:alert(1)" TargetMode="External"/>`,
  ))
  expect(doc.body.textContent).toContain('<b>Plain</b>')
  expect(doc.body.textContent).toContain('Link')
  expect(html + doc.body.innerHTML).not.toMatch(/<script|javascript:|href=/i)
  expect(html.match(/<\/style>/g)).toHaveLength(1)
  expect(lost).toBe(0)
})

it('refuses an attribute that would keep docx-preview busy for minutes, but not the copy of a drawing', async () => {
  const long = '1'.repeat(150_000)
  await expect(docxFrame(await word(p(run('x'), `<w:ind w:left="${long}"/>`)))).rejects.toThrow('endless')
  await expect(docxFrame(await word(p(`<w:r><w:pict><v:shape xmlns:o="urn:o" o:gfxdata="${long}"/></w:pict></w:r>`)))).resolves.toBeTruthy()
})

it('keeps pictures and text boxes inside their paragraph', async () => {
  const box = `<w:r><w:pict><v:shape style="width:9pt"><v:textbox><w:txbxContent>${p(run('in the box'))}</w:txbxContent></v:textbox></v:shape></w:pict></w:r>`
  const { doc } = await drawn(await word(p(`${run('before ')}${PICTURE}${box}${run(' behind')}`, '<w:jc w:val="center"/>')))
  const paragraph = doc.querySelector('img')!.closest('p')!
  expect(paragraph.style.textAlign).toBe('center')
  expect(paragraph.textContent).toBe('before in the box behind')
  expect(doc.querySelector('article')!.querySelectorAll(':scope>p')).toHaveLength(1)
})

it('loads a picture once for all its places, and leaves out what is too much', async () => {
  const read = vi.spyOn(FileReader.prototype, 'readAsDataURL')
  const next = p('<w:r><w:br w:type="page"/></w:r>')
  const file = await word(`${p(PICTURE.repeat(3))}${next}${p(run('b'))}${next}${p(run('c'))}<w:sectPr><w:headerReference w:type="default" r:id="header1"/></w:sectPr>`, { header1: p(PICTURE) }).then(async (bytes) => {
    const zip = await JSZip.loadAsync(bytes)
    zip.file('word/_rels/header1.xml.rels', rels(`<Relationship Id="pic" Type="${REL}/image" Target="media/a.png"/>`))
    return zip.generateAsync({ type: 'arraybuffer' })
  })
  const sources = (doc: Document) => [...doc.querySelectorAll('img')].map((img) => img.getAttribute('src'))
  const data = 'data:image/png;base64,AQID'
  const all = await docxFrame(file)
  const doc = document.implementation.createHTMLDocument('')
  expect(await all.fill(doc)).toBe(0)
  expect(read).toHaveBeenCalledTimes(1)
  expect(sources(doc)).toEqual([data, data, data, data, data, data])

  // the headers count too
  LIMITS.shown = 5 * data.length
  expect(await (await docxFrame(file)).fill(doc)).toBe(1)
  expect(sources(doc)).toEqual([data, data, data, data, data, null])
  LIMITS.pictures = data.length - 1
  expect((await docxFrame(file)).lost).toBeGreaterThan(0)
})

it('does not draw a file with endless elements, also when they come from repeated headers', async () => {
  LIMITS.nodes = 50
  await expect(docxFrame(await word(p('<w:r/>'.repeat(60))))).rejects.toThrow('too many')
  let now = 0
  vi.spyOn(performance, 'now').mockImplementation(() => (now += 50))
  const blocks = Array.from({ length: 8 }, () => block('a', 80)).join('')
  await expect(paged(`<header h="10">${'<i></i>'.repeat(10)}</header><article>${blocks}</article>`)).rejects.toThrow('too many')
})

it('fits the usual page to the panel, and only a wider one gets smaller', () => {
  const mixed = fitPages([800, 800, 1100, 800], null, 416)
  expect(mixed.scale).toBe(0.5)
  expect(mixed.pages).toEqual([1, 1, 800 / 1100, 1])
  expect(mixed.width).toBeCloseTo(416)
  expect(fitPages([800, 1100], 1, 416)).toEqual({ scale: 1, pages: [1, 1], width: 1132 })
  expect(fitPages([], null, 416)).toEqual({ scale: 1, pages: [], width: 0 })
})

it('writes the symbols of Symbol and Wingdings as real characters', async () => {
  expect(realSymbols('\uf0b7', 'Symbol')).toBe('•')
  // U+FE0E: as text, not as a colored emoji
  expect(realSymbols('\uf0a7\uf0d8', 'Wingdings')).toBe('▪\ufe0e➢')
  expect(realSymbols('\uf0fc', "'Wingdings'")).toMatch(/^✓/)
  expect(realSymbols('ü', 'Wingdings')).toMatch(/^✓/)
  expect(realSymbols('\uf02d a', 'Symbol')).toBe('− α')
  expect(realSymbols('\uf001', 'Wingdings')).toBeNull()
  expect(realSymbols('Straße 5', 'Arial')).toBe('Straße 5')

  const symbol = '<w:rFonts w:ascii="Symbol"/>'
  const { doc, css } = await drawn(await word(
    `${p(run('item'), '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>')}${p(`<w:r><w:sym w:font="Wingdings" w:char="F0A7"/></w:r>${run('\uf0b7', symbol)}`)}`,
    { numbering: `<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/><w:lvlText w:val="\uf0b7"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr><w:rPr>${symbol}</w:rPr></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>` },
  ))
  expect(doc.querySelectorAll('article>p')[1].textContent).toBe('▪\ufe0e•')
  expect(css).toContain('"•\\9"')
  expect(css + doc.body.innerHTML).not.toMatch(/Symbol|\uf0b7/)
  // the text starts at the hanging indent
  expect(css).toContain('--hang: 18.00pt')
})

it('counts the pages in headers and footers, and keeps the text of simple fields', async () => {
  const simple = (code: string, text: string) => `<w:fldSimple w:instr=" ${code} ">${run(text)}</w:fldSimple>`
  const { doc, css } = await drawn(await word(
    `${p(run('one'))}${p('<w:r><w:br w:type="page"/></w:r>')}${p(`${run('Figure ')}${simple('SEQ Figure', '3')}`)}<w:sectPr><w:footerReference w:type="default" r:id="footer1"/></w:sectPr>`,
    { footer1: p(`${run('Page ')}${field('PAGE \\* MERGEFORMAT')}${run(' of ')}<w:r><w:fldChar w:fldCharType="begin"/><w:instrText>NUMPAGES</w:instrText><w:fldChar w:fldCharType="end"/></w:r>${run(' / ')}${simple('PAGE', '1')}`) },
  ))
  // the text of a footer stands at the lower edge of its band
  expect(css).toContain('section.docx>footer{align-content:end}')
  expect(sections(doc)).toEqual(['onePage 1 of 2 / 1', 'Figure 3Page 2 of 2 / 2'])
  expect([pageNumber(4, 'lowerRoman'), pageNumber(14, 'upperRoman'), pageNumber(28, 'upperLetter'), pageNumber(3)]).toEqual(['iv', 'XIV', 'BB', '3'])
})

it('gives first, even and other pages their own headers, and starts counting where the file says', async () => {
  const next = p('<w:r><w:br w:type="page"/></w:r>')
  const { doc } = await drawn(await word(
    `${p(run('a'))}${next}${p(run('b'))}${next}${p(run('c'))}<w:sectPr>${['first', 'even', 'default'].map((type, i) => `<w:headerReference w:type="${type}" r:id="header${i + 1}"/>`).join('')}<w:titlePg/><w:pgNumType w:start="5"/></w:sectPr>`,
    { header1: p(run('First ')), header2: p(run('Even ')), header3: p(`${run('Other ')}${field('PAGE')}`), settings: '<w:evenAndOddHeaders/>' },
  ))
  expect(sections(doc)).toEqual(['First a', 'Even b', 'Other 7c'])
})

it('leaves the header out where a first or even page has none, and takes over what a section does not name', async () => {
  const next = p('<w:r><w:br w:type="page"/></w:r>')
  const usual = '<w:headerReference w:type="default" r:id="header1"/>'
  const { doc } = await drawn(await word(`${p(run('a'))}${next}${p(run('b'))}${next}${p(run('c'), `<w:sectPr>${usual}<w:titlePg/></w:sectPr>`)}${p(run('d'))}<w:sectPr/>`, { header1: p(run('Usual ')) }))
  expect(sections(doc)).toEqual(['a', 'Usual b', 'Usual c', 'Usual d'])
  const even = await drawn(await word(`${p(run('a'))}${next}${p(run('b'))}<w:sectPr>${usual}</w:sectPr>`, { header1: p(run('Usual ')), settings: '<w:evenAndOddHeaders/>' }))
  expect(sections(even.doc)).toEqual(['Usual a', 'b'])
})

it('ends a page once, however the file says it', async () => {
  const saved = '<w:r><w:lastRenderedPageBreak/></w:r>'
  const hard = '<w:r><w:br w:type="page"/></w:r>'
  const { doc } = await drawn(await word([
    p(run('1'), '<w:pageBreakBefore/>'), p(hard),
    p(`${saved}${run('2')}${hard}`),
    p(`${saved}${run('3')}`),
    p(`${saved}${run('4')}`, '<w:pageBreakBefore/>'),
    p(`${run('4')}${saved}${run('5')}${saved}${run('6')}`),
    p(run('6'), '<w:sectPr/>'),
    p(`${saved}${run('7')}`), p(run('7'), '<w:sectPr/>'),
    p(run('7')), '<w:sectPr><w:type w:val="continuous"/></w:sectPr>',
  ].join('')))
  expect(sections(doc)).toEqual(['1', '2', '3', '44', '5', '66', '777'])
})

it('gives the number of a list the font of its paragraph', async () => {
  const { doc, css } = await drawn(await word(p(run('x'), '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr><w:rPr><w:rFonts w:ascii="Georgia"/><w:sz w:val="28"/></w:rPr>'), {
    styles: '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri"/><w:sz w:val="22"/></w:rPr></w:rPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:pPr><w:spacing w:line="240" w:lineRule="auto"/></w:pPr><w:rPr><w:sz w:val="20"/></w:rPr></w:style>',
    numbering: '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>',
  }))
  const rules = css.replace(/\s+/g, ' ')
  expect(rules).toMatch(/ \.docx \{ font-family: Calibri[^}]*font-size: 11.00pt/)
  expect(rules).toMatch(/\.docx p, p\.docx_normal \{[^}]*line-height: 1.220;[^}]*font-size: 10.00pt/)
  expect(rules).toMatch(/p\.docx-look-0::before\{font-family:Georgia,serif;font-size:14.00pt\}/)
  expect(doc.querySelector('p')!.className).toContain('docx-look-0')
})

it('leaves no room between list items when the file says so', async () => {
  const item = (text: string) => p(run(text), '<w:pStyle w:val="L"/>')
  const { doc } = await drawn(await word(`${item('a')}${item('b')}${p(run('c'))}`, { styles: '<w:style w:type="paragraph" w:styleId="L"><w:name w:val="L"/><w:pPr><w:contextualSpacing/></w:pPr></w:style>' }))
  expect([...doc.querySelectorAll<HTMLElement>('article>p')].map((el) => [el.style.marginTop, el.style.marginBottom])).toEqual([['', '0px'], ['0px', ''], ['', '']])
})

it('puts tabs at their stops', () => {
  const stops = [{ at: 300, style: 'center' }, { at: 600, style: 'right', fill: '.' }]
  expect(tabWidths([{ x: 40, text: 50 }, { x: 90, text: 80 }], stops, 48, 610)).toEqual([{ width: 235 }, { width: 195, fill: '.' }])
  // behind the last stop the standard ones follow; a text that is too long pushes on
  expect(tabWidths([{ x: 50, text: 10 }, { x: 60, text: 10 }], [{ at: 60, style: 'left' }], 48, 610).map((t) => t.width)).toEqual([10, 26])
  expect(tabWidths([{ x: 200, text: 500 }], [stops[1]], 48, 610)[0].width).toBe(0)
})

it('reads tab stops from the paragraph, its style and "clear"', async () => {
  const tabs = (...list: [string, number][]) => `<w:tabs>${list.map(([kind, at]) => `<w:tab w:val="${kind}" w:pos="${at}"/>`).join('')}</w:tabs>`
  const seen: string[] = []
  const page = await docxFrame(await word(p('<w:r><w:tab/></w:r>', `<w:pStyle w:val="T"/>${tabs(['clear', 1000], ['right', 9000])}`), { styles: `<w:style w:type="paragraph" w:styleId="T"><w:name w:val="T"/><w:pPr>${tabs(['left', 1000], ['center', 4000])}</w:pPr></w:style>` }))
  const doc = document.implementation.createHTMLDocument('')
  const plain = doc.importNode.bind(doc)
  vi.spyOn(doc, 'importNode').mockImplementation(((node: Element, deep: boolean) => {
    seen.push(node.querySelector('w-tab')!.getAttribute('title')!)
    return plain(node, deep)
  }) as typeof doc.importNode)
  await page.fill(doc)
  expect(seen).toEqual(['200 center null;450 right null'])
})

/** jsdom has no layout: every block here is as high as its `h`, and stands under the one before. */
function fakeHeights() {
  const height = (el: Element): number => Number(el.getAttribute('h') ?? [...el.children].reduce((sum, c) => sum + height(c), 0))
  const top = (el: Element): number => {
    const parent = el.parentElement
    if (!parent || el.localName === 'section') return 0
    let y = top(parent)
    if (el.localName !== 'td') for (let c = el.previousElementSibling; c; c = c.previousElementSibling) y += height(c)
    return y
  }
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.localName === 'section' ? Math.max(100, height(this)) : height(this)
  })
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    return new DOMRect(0, top(this), 10, height(this))
  })
}
async function paged(inner: string, saved = false) {
  fakeHeights()
  const root = document.createElement('div')
  root.innerHTML = `<section class="docx" style="min-height:100px;padding:0">${inner}</section>`
  document.body.replaceChildren(root)
  await layOut(root, { sections: [{}], evenAndOdd: false, saved, tab: 36 })
  return [...root.querySelectorAll('section')].map((s) => s.textContent)
}
const block = (text: string, h: number, more = '') => `<p h="${h}" ${more}>${text}</p>`

it('cuts a file without saved page breaks at the height of the page', async () => {
  const blocks = ['a', 'b', 'c', 'd', 'e'].map((t) => block(t, 40)).join('')
  expect(await paged(`<header h="10">H</header><article><w-section></w-section>${blocks}</article><footer h="10">F<w-page class="PAGE"></w-page></footer>`)).toEqual(['HabF1', 'HcdF2', 'HeF3'])
  // where pages end is saved: another font makes a page a little longer, no more
  expect(await paged(`<article>${blocks.slice(0, blocks.indexOf('<p h="40" >c'))}${block('c', 35)}</article>`, true)).toEqual(['abc'])
})

it('cuts a paragraph between two lines and leaves no line alone', async () => {
  const text = (lines: number, more = '') => `<p h="${lines * 20}" lines="${lines}" ${more}>${Array.from({ length: lines }, (_, i) => `${i}${i}${i}${i}`).join('')}</p>`
  expect(await paged(`<article>${block('a', 40)}${text(5)}</article>`)).toEqual(['a000011112222', '33334444'])
  // the fourth line would fit, but not the last one alone on the next page
  expect(await paged(`<article>${block('a', 20)}${text(5)}</article>`)).toEqual(['a000011112222', '33334444'])
  // one line alone at the foot of the page, or "keep lines together": the whole paragraph moves
  expect(await paged(`<article>${block('a', 80)}${text(4)}</article>`)).toEqual(['a', '0000111122223333'])
  expect(await paged(`<article>${block('a', 40)}${text(4, 'class="docx-lines"')}</article>`)).toEqual(['a', '0000111122223333'])
})

it('takes a heading along, lets a block higher than a page stand, and keeps two articles apart', async () => {
  expect(await paged(`<article>${block('a', 60)}${block('Title', 20, 'class="docx-keep"')}${block('b', 40)}</article>`)).toEqual(['a', 'Titleb'])
  expect(await paged(`<article>${block('a', 30)}${block('high', 300)}${block('b', 30)}</article>`)).toEqual(['a', 'high', 'b'])
  await paged(`<article id="x">${block('a', 60)}</article><article id="y">${block('b', 30)}${block('c', 30)}</article>`)
  expect([...document.querySelectorAll('article')].map((a) => a.id + a.textContent)).toEqual(['xa', 'yb', 'yc'])
})

it('cuts tables between rows, repeats their headings and goes on with merged cells', async () => {
  const rows = [1, 2, 3, 4, 5].map((n) => `<tr h="20"><td ${n === 3 ? 'rowspan="3"' : n > 3 ? 'style="display:none"' : ''}>${n === 3 ? 'm' : ''}</td><td>${n}</td></tr>`).join('')
  expect(await paged(`<article><table><tr class="docx-head" h="20"><td>N</td><td>T</td></tr>${rows}</table></article>`)).toEqual(['NT12m34', 'NT5'])
  const spans = [...document.querySelectorAll<HTMLTableCellElement>('td[rowspan]')].map((c) => [c.rowSpan, c.style.display])
  expect(spans).toEqual([[2, ''], [1, '']])
})

it('puts notes on the page of their number and counts on', async () => {
  const note = '<w-note></w-note><sup>1</sup>'
  expect(await paged(`<article>${block(`a${note}`, 60)}${block(`b${note}`, 60)}</article><ol><li h="10">x</li><li h="10">y</li></ol>`)).toEqual(['a1x', 'b2y'])
  expect([...document.querySelectorAll('ol')].map((l) => l.start)).toEqual([1, 2])
})

it('draws every formula, also what docx-preview leaves out', async () => {
  const M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
  const r = (text: string, look = '') => `<m:r>${look && `<m:rPr>${look}</m:rPr>`}<w:rPr><w:rFonts w:ascii="Cambria Math"/></w:rPr><m:t>${text}</m:t></m:r>`
  const e = (text: string) => `<m:e>${r(text)}</m:e>`
  const mean = `<m:acc><m:accPr><m:chr m:val="&#x305;"/></m:accPr>${e('x')}</m:acc>${r('=')}<m:nary><m:naryPr><m:chr m:val="∑"/></m:naryPr><m:sub>${r('i=1')}</m:sub><m:sup>${r('n')}</m:sup><m:e><m:sSubSup>${e('x')}<m:sub>${r('i')}</m:sub><m:sup>${r('2')}</m:sup></m:sSubSup></m:e></m:nary>`
  const { doc } = await drawn(await word(
    p(`${run('Vorher ')}<m:oMath ${M}><m:d>${e('a+1,5')}</m:d><m:groupChr>${e('b')}</m:groupChr>${r('sin', '<m:sty m:val="p"/>')}${r('wenn x', '<m:nor/>')}</m:oMath>${run(' nachher')}`)
    + p(`<m:oMathPara ${M}><m:oMath>${mean}</m:oMath></m:oMathPara>`)))
  const [first, second] = doc.querySelectorAll('math')
  const show = (el: Element): string => (el.children.length ? `${el.localName}(${[...el.children].map(show).join(' ')})` : `${el.textContent}`)
  expect(show(first)).toBe('math(mrow(( mrow(a + 1,5) )) munder(mrow(b) ⏟) sin wenn\u00a0x)')
  expect(first.querySelectorAll('mi[mathvariant=normal]')).toHaveLength(1)
  expect(show(second)).toBe('math(mover(mrow(x) ¯) = munderover(∑ mrow(i = 1) mrow(n)) mrow(msubsup(mrow(x) mrow(i) mrow(2))))')
  expect(second.getAttribute('display')).toBe('block')
  expect(sections(doc)[0]).toMatch(/^Vorher .* nachher/)
})

it('makes a table that is wider than its page smaller until it fits', async () => {
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(50)
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const letters = parseFloat(this.querySelector<HTMLElement>('td')?.style.fontSize || '16')
    // the padding does not shrink with the letters here: it takes more than one round
    return this.localName === 'table' ? new DOMRect(50, 0, Number(this.getAttribute('w')) * (letters / 16) + 40, 10) : new DOMRect(0, 0, 500, 100)
  })
  const root = document.createElement('div')
  root.innerHTML = '<section class="docx" style="min-height:100px;padding-right:50px"><article><table w="800"><colgroup><col style="width:600pt"></colgroup><tr><td style="font-size:16px">a</td></tr></table><table w="350"><tr><td style="font-size:16px">b</td></tr></table></article></section>'
  document.body.replaceChildren(root)
  await layOut(root, { sections: [{}], evenAndOdd: false, saved: false, tab: 36 })
  const [wide, narrow] = root.querySelectorAll('table')
  expect(wide.getBoundingClientRect().right).toBeLessThanOrEqual(501)
  expect(parseFloat(wide.querySelector('col')!.style.width)).toBeLessThan(600)
  expect(narrow.querySelector('td')!.style.fontSize).toBe('16px')
})
