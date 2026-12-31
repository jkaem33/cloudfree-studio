import { describe, expect, it } from 'vitest'
import { findTerms, foldWithMap, markedParts } from './chatSearch'
import { mightHaveMath, normalizeMath, withoutOpenFormula } from './math'
import { ownWords, quoteParts } from './quotes'
import { pageFromHref, remarkPageLinks, splitPages } from './pageLinks'
import { resolveLang } from './highlight'
import { isOutsideLink, previewDocument } from '../components/Markdown'
import { docCut, docMeta, docUnsearched, pageRanges } from '../components/ChatDocuments'
import type { ChatDocument } from '../api/types'
import { setLang } from '../i18n'

describe('chat search helpers', () => {
  it('folds like the server: case, accents, ß', () => {
    const { folded, map } = foldWithMap('Große Über')
    expect(folded).toBe('grosse uber')
    expect(map[3]).toBe(3)
    expect(map[4]).toBe(3)
  })
  it('finds folded terms in the original text', () => {
    const text = 'Die Straße und die STRASSE'
    const found = findTerms(text, ['strasse'])
    expect(found.map(([s, e]) => text.slice(s, e))).toEqual(['Straße', 'STRASSE'])
  })
  it('splits text into marked parts and ignores bad marks', () => {
    expect(markedParts('Hallo Welt', [[6, 10]])).toEqual([
      { text: 'Hallo ', mark: false },
      { text: 'Welt', mark: true },
    ])
    expect(markedParts('abc', [[2, 9]])).toEqual([{ text: 'abc', mark: false }])
  })
})

describe('quotes in an own message', () => {
  it('are told apart from the own words', () => {
    expect(quoteParts('> Alfama\n>\n> Sintra\n\nWhy?')).toEqual([{ quote: true, text: 'Alfama\n\nSintra' }, { quote: false, text: 'Why?' }])
    expect(quoteParts('a > b\n>>> print(1)')).toEqual([{ quote: false, text: 'a > b\n>>> print(1)' }])
    expect(ownWords('> Alfama\n\nWhy?')).toBe('Why?')
    expect(ownWords('> Alfama')).toBe('Alfama')
  })
})

describe('formulas', () => {
  it('that are not complete yet wait while the answer is written', () => {
    const shown = (text: string) => [...text].map((_, i) => withoutOpenFormula(text.slice(0, i + 1)))
    for (const text of ['Es gilt $E = mc^2$ immer.', 'Es gilt \\(\\frac{a}{b}\\) und $\\frac{a}{b}$.', 'So:\n\n$$\na = b\n$$\n\nFertig']) {
      const formula = /\$\$[\s\S]*?\$\$|\$.*?\$|\\\(.*?\\\)/g
      for (const step of shown(text)) expect(step.replace(formula, '')).not.toMatch(/[$\\]/)
      expect(shown(text).at(-1)).toBe(text)
    }
    for (const text of ['Das kostet $5 oder mehr', 'Der Preis in US$ steigt', '`$HOME` und', '```\n$x = 1']) expect(withoutOpenFormula(text)).toBe(text)
  })
  it('turns \\( \\), \\[ \\] and clear $…$ into remark-math dollars', () => {
    expect(normalizeMath('Es gilt \\(E = mc^2\\).')).toBe('Es gilt $$E = mc^2$$.')
    expect(normalizeMath('Also:\n\\[\n\\int_0^1 x\\,dx\n\\]\nFertig')).toContain('\n$$\n\\int_0^1 x\\,dx\n$$\n')
    expect(normalizeMath('Für $x^2$ und $n$ gilt')).toBe('Für $$x^2$$ und $$n$$ gilt')
  })
  it('leaves prices and code alone', () => {
    const prices = 'Das kostet 5 $ und $10 im Monat.'
    expect(normalizeMath(prices)).toBe(prices)
    const code = 'Text `$x^2$` und\n```bash\necho $HOME $x^2$\n```\n'
    expect(normalizeMath(code)).toBe(code)
    expect(mightHaveMath('kein Geld')).toBe(false)
  })
})

describe('page links', () => {
  it('links S. 3 and Seite 12 within the page range', () => {
    const parts = splitPages('Siehe (S. 3) und Seite 12, nicht S. 99.', 20)
    const links = parts.filter((p) => p.type === 'link').map((p) => p.url)
    expect(links).toEqual(['#seite-3', '#seite-12'])
    expect(parts.map((p) => (p.type === 'link' ? `[${p.children![0].value}]` : p.value)).join('')).toBe(
      'Siehe [S. 3] und [Seite 12], nicht S. 99.',
    )
  })
  it('links English page references too', () => {
    const parts = splitPages('See (p. 3) and page 12, not p. 99 or step 3.', 20)
    expect(parts.filter((p) => p.type === 'link').map((p) => p.url)).toEqual(['#seite-3', '#seite-12'])
  })
  it('does not touch code or links in the tree', () => {
    const tree = {
      type: 'root',
      children: [
        { type: 'paragraph', children: [{ type: 'text', value: 'S. 2' }, { type: 'inlineCode', value: 'S. 2' }] },
        { type: 'code', value: 'S. 2' },
      ],
    }
    remarkPageLinks({ maxPage: 5 })(tree)
    const para = tree.children[0] as { children: { type: string }[] }
    expect(para.children.map((c) => c.type)).toEqual(['link', 'inlineCode'])
    expect(tree.children[1].type).toBe('code')
  })
  it('reads the page back from the href', () => {
    expect(pageFromHref('#seite-7')).toBe(7)
    expect(pageFromHref('https://x')).toBeNull()
  })
})

describe('code', () => {
  it('maps fence names to the shipped grammars', () => {
    expect(resolveLang('py')).toBe('python')
    expect(resolveLang('TS')).toBe('typescript')
    expect(resolveLang('zsh')).toBe('bash')
    expect(resolveLang('brainfuck')).toBeNull()
    expect(resolveLang(undefined)).toBeNull()
  })
  it('seals the HTML preview: no network, no scripts', () => {
    const doc = previewDocument('<script>fetch("https://x")</script><p>Hi</p>')
    expect(doc).toContain("default-src 'none'")
    expect(doc.indexOf('Content-Security-Policy')).toBeLessThan(doc.indexOf('<script>'))
  })
  it('links only to addresses outside Studio', () => {
    for (const href of ['https://a.example/x', 'HTTP://a.example', 'mailto:a@example.org', '#user-content-fn-1']) expect(isOutsideLink(href)).toBe(true)
    for (const href of ['/api/chats/1/export', 'api/x', '//a.example', '../x', '', undefined]) expect(isOutsideLink(href)).toBe(false)
  })
  it('leaves no element in the preview that contacts a host by itself', () => {
    const own = (doc: string) => doc.slice(doc.indexOf('</style>') + 8)
    const hint = own(previewDocument('<LINK rel=preconnect href="https://a.example"><link\n rel=dns-prefetch href=//b.example>'))
    expect(hint).toBe('<x-LINK rel=preconnect href="https://a.example"><x-link\n rel=dns-prefetch href=//b.example>')
    const frames = own(previewDocument('<meta http-equiv=refresh content="0;url=https://a.example"><iframe srcdoc="&lt;link>"></iframe><object/><base href=x>'))
    expect(frames).not.toMatch(/<\/?(meta|iframe|object|base)/i)
    // everything else stays as it is
    expect(own(previewDocument('<main><linkage></linkage><b>a < b</b></main>'))).toBe('<main><linkage></linkage><b>a < b</b></main>')
    expect(previewDocument('')).toContain('x-dns-prefetch-control')
  })
})

describe('documents', () => {
  const base: ChatDocument = {
    id: 'a',
    name: 'Mietvertrag.pdf',
    kind: 'pdf',
    size: 1,
    page_count: 12,
    pages_total: 12,
    chars: 30000,
    chars_total: 30000,
    truncated: false,
    tokens: 9400,
  }
  it('describes the length', () => {
    expect(docMeta(base)).toBe('12 pages')
    expect(docMeta({ ...base, pages_total: 1 })).toBe('1 page')
    expect(docCut(base)).toBeNull()
    expect(docCut({ ...base, truncated: true, page_count: 23, pages_total: 80 })).toBe('Only p. 1–23 of 80')
    expect(docCut({ ...base, kind: 'md', truncated: true })).toBe('Only the beginning')
    expect(docMeta({ ...base, kind: 'docx', pages_total: null, page_count: null, tokens: 1700 })).toBe('about 3 pages of text')
    expect(docMeta({ ...base, kind: 'docx', pages_total: null, page_count: null, tokens: 360 })).toBe('about 1 page of text')
    expect(docMeta({ ...base, kind: 'md', pages_total: null, page_count: null, tokens: 300 })).toBe('less than a page of text')
  })
  it('says of a long one how long it is, and that nothing is missing', () => {
    const long: ChatDocument = { ...base, truncated: true, by_question: true, page_count: 23, pages_total: 80, chars_total: 160000 }
    expect([docMeta(long), docCut(long), docUnsearched(long)]).toEqual(['80 pages', null, null])
    expect(docMeta({ ...long, kind: 'docx', page_count: null, pages_total: null })).toBe('about 100 pages of text')
    expect(docCut({ ...long, pages_total: 900, searched: 500 })).toBe('only p. 1–500 are searched')
    expect(docCut({ ...long, kind: 'txt', searched: 0 })).toBe('only the beginning is searched')
  })
  it('names pages as ranges', () => {
    expect(pageRanges([1, 2, 3, 45, 78, 79])).toBe('1–3, 45, 78–79')
    expect(pageRanges([1, 3, 5, 7, 9, 11])).toBe('1, 3, 5, 7, 9 …')
  })
  it('describes the length in German', () => {
    setLang('de', { persist: false })
    try {
      expect(docMeta(base)).toBe('12 Seiten')
      expect(docCut({ ...base, truncated: true, page_count: 23, pages_total: 80 })).toBe('Nur S. 1–23 von 80')
      expect(docMeta({ ...base, kind: 'md', pages_total: null, page_count: null, tokens: 300 })).toBe('weniger als eine Seite Text')
    } finally {
      setLang('en', { persist: false })
    }
  })
})
