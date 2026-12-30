import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { splitMarkdownBlocks, tooMuchMarkdown } from './markdownBlocks'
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

  it('knows that a line with a backtick behind three is no code', () => {
    expect(splitMarkdownBlocks('```js` is a mark\n\nB')).toEqual(['```js` is a mark\n\n', 'B'])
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

const x = (part: string, n: number) => part.repeat(n)

describe('tooMuchMarkdown', () => {
  it.each([
    ['a very long text', x('word ', 100_000)],
    ['a list of very many lines', x('- a\n  - b\n', 15_000)],
    ['the same with old line ends', x('- a\r  - b\r', 15_000)],
    ['the same behind a line that only looks like code', '```a`b\n' + x('- a\n  - b\n', 15_000)],
    ['one quote and very many lines that go on with it', '\ufeff> a\n' + x('b\n', 20_000)],
    ['the same in a list, after an empty line', '- a\n\n  b\n' + x('b\n', 20_000)],
    ['many levels in many lines', x(x('- ', 50) + 'a\n\nb\n\n', 2_000)],
    ['headings with a line below', x('a\n===\n', 20_000)],
    ['a footnote whose name has an odd line end', '[^a\\\u2028]: a\n' + x('b\n', 100_000)],
    ['an address that seems to end again and again', 'www.a' + x('.', 200_000) + 'a'],
    ['the same with signs that have names', 'https://a.b/' + x('&a;)', 50_000) + 'a'],
    ['many such addresses', x('www.a.b' + x(')', 900) + 'a ', 300)],
  ])('is true for %s', (_name, text) => {
    expect(tooMuchMarkdown(text)).toBe(true)
  })

  it.each([
    ['an ordinary answer', ANSWER],
    ['a long report', x('## Part\n\nSome **bold** words, a [link](https://example.org) and `code`.\n\n- one\n- **two**\n\n', 2_000)],
    ['a long list', x('- a **strong** point with *two* marks\n', 5_000)],
    ['a long table', '| a | b | c |\n|---|---|---|\n' + x('| **1** | 2 | 3 |\n', 5_000)],
    ['a table of very many rows', '|a|\n|-|\n' + x('| 12 |\n', 40_000)],
    ['a program', '```c\n' + x('int *a[3] = **b;\n', 12_000) + '```'],
    ['tables of contents and lines of stars', x('Part one ' + x('.', 90) + ' 7\n' + x('*', 100) + '\n', 1_000)],
    ['a program of very many lines', '- first\n\n```\n' + x('a = 1\n', 45_000) + '```'],
  ])('is false for %s', (_name, text) => {
    expect(tooMuchMarkdown(text)).toBe(false)
  })
})

describe('texts made to stop the parser', () => {
  const html = (text: string) => renderToStaticMarkup(<Markdown text={text} />)
  const words = (text: string) => html(text).split(/<[^>]*>/).join('').replace(/&gt;/g, '>').replace(/&lt;/g, '<')
  // each mark of these looks back at all the others: minutes without a limit
  const marks = x('a* ', 90_000)
  it.each([
    ['marks alone', marks],
    ['behind a line that only looks like code', '```a`b\n' + marks],
    ['behind code that ends with its list item', '- a\n  ```\n' + marks],
    ['behind code that begins with its list item', '- ```\n  ```\n  ' + marks],
    ['behind three backticks in a comment', '<!--\n```\n-->\n' + marks],
    ['behind code closed with an old line end', '```\n```\r' + marks],
    ['in numbers that are no list', 'x\n' + x('2. a* a* a*\n', 20_000)],
    ['in what only looks like a table', 'a|b\n:-:-|-\n' + x('a* a* a* |\n', 20_000)],
    ['brackets', x('] ', 140_000)],
    ['escaped signs', x('a\\?>', 70_000)],
    ['comments that never end', x('a<!--', 58_000)],
    ['titles that never end', x('[a](b (', 40_000)],
    ['one endless word of addresses', x('_www.', 55_000)],
    ['closing brackets far behind their opening one', '![' + x('. ', 70_000) + x(']', 140_000)],
    ['one open bracket before very many words', '[' + x('a ', 140_000)],
  ])('are read in no time: %s', (_name, text) => {
    const begin = Date.now()
    const out = html(text)
    expect(Date.now() - begin).toBeLessThan(10_000)
    expect(out.length).toBeGreaterThan(text.length / 2)
  }, 300_000)

  it('lose no sign, and what stands before keeps its form', () => {
    const text = x('*a_ ~b [c <d \n', 20_000).trim()
    // no diff of such texts in the output
    expect(words(`**first**\n\n${text}`).replace(/\s+/g, '') === 'first' + text.replace(/\s+/g, '')).toBe(true)
    expect(html(`**first**\n\n${text}`).includes('<strong>first</strong>')).toBe(true)
  }, 60_000)

  it('a table whose short rows would be filled up to millions of cells stands there as it was written', () => {
    const table = `${x('|a', 5_000)}|\n${x('|-', 5_000)}|\n${x('|b\n', 5_000)}`
    const out = html(`> ${table.replace(/\n(?=.)/g, '\n> ')}\n**after**`)
    expect([out.includes('<table>'), out.includes('|b')]).toEqual([false, true])
    expect(html('|a|\n|-|\n|b|')).toContain('<table>')
  }, 60_000)

  it('does not go too deep, however the levels are written', () => {
    // the page shows such a text as it was written, see Markdown.test.tsx
    for (const text of [x('>', 1_000), x('- ', 1_000) + 'x', x('[^a]: ', 1_000), Array.from({ length: 300 }, (_, i) => x(' \t', i) + '- a').join('\n'), '```a`b\n' + x('> ', 1_000)])
      expect(() => html(text)).toThrow('nested too deeply')
    expect(html(Array.from({ length: 12 }, (_, i) => x('    ', i) + '- a').join('\n')).match(/<ul>/g)).toHaveLength(12)
    expect(html('```\n' + x(' ', 300) + '- a\n' + x('> ', 200) + '\n```').includes('<blockquote>')).toBe(false)
  })

  it('formats a long text to its end', () => {
    const report = html(x('## Part\n\nSome **bold** words, a [link](https://example.org), `code` and a@example.org.\n\n- one\n- **two**\n\n', 1_500))
    for (const part of ['<strong>bold</strong>', '<strong>two</strong>', 'href="https://example.org"', '<code>code</code>', 'href="mailto:a@example.org"'])
      expect(report.split(part).length).toBe(1_501)
    expect(html('```c\n' + x('int *a[3] = **b;\n', 12_000) + '```\n\n**end**').includes('<strong>end</strong>')).toBe(true)
    const links = html(x('see [a](https://example.org) and *b*,\n', 400))
    expect(links.split('<em>b</em>').length).toBe(401)
  }, 60_000)

  it('counts what formulas put on lines of their own', () => {
    const text = '$$\n\\[> a\n' + x('b\n', 20_000) + '\\]'
    expect(tooMuchMarkdown(text)).toBe(false)
    expect(html(text).includes('cannot be shown with formatting')).toBe(true)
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

describe('marks of a chat template in an answer', () => {
  const html = (text: string) => renderToStaticMarkup(<Markdown text={text} streaming={false} />)

  it('are shown in a sentence, at the start of a line and in code', () => {
    expect(html('Die Marke <think> beginnt und </think> endet.')).toContain('Die Marke &lt;think&gt; beginnt und &lt;/think&gt; endet.')
    expect(html('Davor\n\n<think>\nInnen\n</think>\n\nDanach')).toMatch(/&lt;think&gt;\s+Innen\s+&lt;\/think&gt;/)
    expect(html('`</think>`')).toContain('<code>&lt;/think&gt;</code>')
  })

  it('do not bring other HTML into the answer', () => {
    expect(html('Ein <img src="x" onerror="y"> Bild')).toContain('<p>Ein  Bild</p>')
    expect(html('<think><img src="x">')).not.toContain('<img')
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
