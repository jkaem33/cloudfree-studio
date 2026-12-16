import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { splitMarkdownBlocks } from './markdownBlocks'
import { Markdown } from '../components/Markdown'

const ANSWER = `# Überschrift

Ein Absatz mit **fett** und \`code\`.

- Punkt eins
- Punkt zwei

1. erster

2. zweiter (lockere Liste)

\`\`\`python
def f():

    return 1
\`\`\`

> Zitat

| a | b |
|---|---|
| 1 | 2 |

Text mit Fußnote.[^1]

[^1]: Die Fußnote
    mit eingerückter Fortsetzung.

Letzter Absatz, noch nicht fer`

describe('splitMarkdownBlocks', () => {
  it('gives back the exact text when joined, for every prefix of a streamed answer', () => {
    for (let n = 0; n <= ANSWER.length; n++) {
      const prefix = ANSWER.slice(0, n)
      expect(splitMarkdownBlocks(prefix).join('')).toBe(prefix)
    }
  })

  it('cuts at blank lines between top-level blocks', () => {
    expect(splitMarkdownBlocks('# T\n\nAbsatz eins\n\nAbsatz zwei')).toEqual(['# T\n\n', 'Absatz eins\n\n', 'Absatz zwei'])
  })

  it('never cuts inside a code fence, a loose list or before indented text', () => {
    const blocks = splitMarkdownBlocks(ANSWER.replace(/\n\nText mit Fußnote[\s\S]*?Fortsetzung\./, ''))
    expect(blocks.length).toBeGreaterThan(5)
    const fence = blocks.find((b) => b.includes('```python'))!
    expect(fence).toContain('return 1\n```')
    expect(blocks.find((b) => b.includes('1. erster'))).toContain('2. zweiter')
    expect(blocks[blocks.length - 1]).toBe('Letzter Absatz, noch nicht fer')
    const indented = splitMarkdownBlocks('- Punkt\n\n    eingerückt\n\nDanach')
    expect(indented).toEqual(['- Punkt\n\n    eingerückt\n\n', 'Danach'])
  })

  it('does not cut answers with footnote or link definitions', () => {
    expect(splitMarkdownBlocks(ANSWER)).toEqual([ANSWER])
    expect(splitMarkdownBlocks('Siehe [Doku][d].\n\n[d]: https://example.org\n\nMehr')).toHaveLength(1)
  })

  it('keeps an unclosed fence open to the end (still streaming)', () => {
    const blocks = splitMarkdownBlocks('Vorher\n\n```\ncode\n\nmehr code')
    expect(blocks).toEqual(['Vorher\n\n', '```\ncode\n\nmehr code'])
  })

  it('handles ~~~ fences and longer closing fences', () => {
    const text = 'A\n\n~~~~\nx\n\n~~~\ny\n~~~~~\n\nB'
    expect(splitMarkdownBlocks(text)).toEqual(['A\n\n', '~~~~\nx\n\n~~~\ny\n~~~~~\n\n', 'B'])
  })

  it('does not make empty blocks from leading blank lines', () => {
    expect(splitMarkdownBlocks('\n\nHallo\n\nWelt')).toEqual(['\n\nHallo\n\n', 'Welt'])
    expect(splitMarkdownBlocks('')).toEqual([])
  })
})

describe('Markdown while streaming', () => {
  // react-markdown puts a "\n" text node between top-level blocks; between block elements
  // (white-space: normal in .md) it does not render, so compare without it
  const html = (text: string, streaming: boolean) =>
    renderToStaticMarkup(<Markdown text={text} streaming={streaming} />).replace(/>\n</g, '><')

  it('renders the same HTML in blocks as in one piece', () => {
    const noFootnote = ANSWER.replace(/\n\nText mit Fußnote[\s\S]*?Fortsetzung\./, '').replace(/fer$/, 'fertig.')
    const samples = [noFootnote, ANSWER, '# Titel\n\nAbsatz\n\n- a\n- b\n\nSchluss', 'Nur ein Absatz']
    for (const text of samples) expect(html(text, true)).toBe(html(text, false))
    expect(splitMarkdownBlocks(noFootnote).length).toBeGreaterThan(5) // really rendered in blocks
  })

  it('stays equal for every prefix while the answer streams in', () => {
    const text = '## Plan\n\nErst das.\n\n1. eins\n2. zwei\n\n```js\nconst a = 1\n\nconst b = 2\n```\n\nFertig.'
    for (let n = 1; n <= text.length; n += 3) {
      const prefix = text.slice(0, n)
      expect(html(prefix, true)).toBe(html(prefix, false))
    }
  })
})

describe('Markdown structure for screen readers', () => {
  const html = (text: string) => renderToStaticMarkup(<Markdown text={text} streaming={false} />)

  it('starts headings of an answer below the message heading (h2), with the same classes', () => {
    const out = html('# Eins\n\n## Zwei\n\n### Drei\n\n#### Vier\n\n##### Fünf')
    expect(out).toContain('<h3 class="md-h1">Eins</h3>')
    expect(out).toContain('<h4 class="md-h2">Zwei</h4>')
    expect(out).toContain('<h5 class="md-h3">Drei</h5>')
    expect(out).toContain('<h6 class="md-h4">Vier</h6>')
    expect(out).toContain('<h6 class="md-h4">Fünf</h6>')
    expect(out).not.toMatch(/<h[12][ >]/)
  })

  it('wraps tables in a plain scroller until they are measured wider than the answer', () => {
    const out = html('| a | b |\n|---|---|\n| 1 | 2 |')
    expect(out).toContain('<div class="md-table"><table>')
    expect(out).not.toContain('tabindex')
  })
})
