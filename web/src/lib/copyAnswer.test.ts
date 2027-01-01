// @vitest-environment jsdom
import { expect, it, vi } from 'vitest'
import { copyText } from '../components/ui'
import { copyOf, signsOf } from './copyAnswer'

const ANSWER = `## Kosten

Das kostet **5 €** und *etwas* Zeit, siehe [Beispiel](https://beispiel.de/seite) oder https://beispiel.de.

1. Erster Punkt
   - Unterpunkt mit \`code\`
   - [x] erledigt
2. Zweiter Punkt[^1]

| Posten | Betrag |
|---|---|
| Miete | 600 € |

> Liebe Nutzer*innen

\`\`\`
Sehr geehrte Damen,
**kein** Fett
\`\`\`

Es gilt \\(a^2 + b^2\\).

[^1]: Eine Fußnote.
`

it('gives other programs text without signs, and a page to those that keep formatting', () => {
  const { text, html } = copyOf(ANSWER)
  expect(text).toBe(`Kosten

Das kostet 5 € und etwas Zeit, siehe Beispiel (https://beispiel.de/seite) oder https://beispiel.de.

1. Erster Punkt
   - Unterpunkt mit code
   - ☑ erledigt
2. Zweiter Punkt¹

Posten\tBetrag
Miete\t600 €

Liebe Nutzer*innen

Sehr geehrte Damen,
**kein** Fett

Es gilt a^2 + b^2.

¹ Eine Fußnote.`)
  expect(html).toContain('<h2>Kosten</h2><p>Das kostet <strong>5 €</strong> und <em>etwas</em> Zeit')
  expect(html).toContain('<a href="https://beispiel.de/seite">Beispiel</a>')
  expect(html).toMatch(/<th [^>]*>Posten<\/th>.*<td [^>]*>600 €<\/td>/)
  expect(html).toContain('<ol><li>Erster Punkt<ul><li>Unterpunkt mit <code>code</code></li><li>☑ erledigt</li></ul></li>')
  expect(copyOf('1. [x] eins\n\n2. [ ] zwei').html).toBe('<ol><li><p>☑ eins</p></li><li><p>☐ zwei</p></li></ol>')
})

it('names the sources as the screen does, with plain numbers, and lists them below', () => {
  const passages = [{ n: 1, rel: 'Contracts/lease.pdf', seite: 3 }, { n: 2, rel: 'never named.md' }, { n: 3, rel: 'a<b>.md', zeile: 12 }]
  const answer = 'It is **840 euros** ([W1]), see [W1, W3].\n\n- Not known: [W9]\n\n```\nlist[W1]\n```\n\nAnd `x[W1]` stays.'
  const { text, html } = copyOf(answer, passages)
  expect(text).toBe('It is 840 euros [1], see [1] [3].\n\n- Not known: [W9]\n\nlist[W1]\n\nAnd x[W1] stays.\n\nSources\n[1] Contracts/lease.pdf, p. 3\n[3] a<b>.md, from line 12')
  expect(html).toContain('<p>It is <strong>840 euros</strong> [1], see [1] [3].</p>')
  expect(html).toMatch(/<p><strong>Sources<\/strong><br>\[1\] Contracts\/lease\.pdf, p\. 3<br>\[3\] a&lt;b&gt;\.md, from line 12<\/p>$/)
  expect(signsOf(answer, passages)).toContain('**840 euros** [1], see [1] [3].')
  expect(signsOf(answer, passages)).toMatch(/`x\[W1\]` stays\.\n\n\*\*Sources\*\*\n\n- \[1\] Contracts\/lease\.pdf, p\. 3\n- \[3\] a<b>\.md, from line 12$/)
  // no passages with the question, or none named: nothing is added
  expect(copyOf(answer).text).toContain('([W1]), see [W1, W3]')
  expect(copyOf('840 euros.', passages)).toEqual({ html: '<p>840 euros.</p>', text: '840 euros.' })
})

it('tells a footnote from a source with the same number', () => {
  const { text, html } = copyOf('Three rents.[^1] So says the contract [W1].[^a]\n\n[^1]: Section 551.\n[^a]: Page 3.', [{ n: 1, rel: 'lease.pdf' }])
  expect(text).toBe('Three rents.¹ So says the contract [1].[a]\n\n¹ Section 551.\n\n[a] Page 3.\n\nSources\n[1] lease.pdf')
  expect(html).toContain('<p>Three rents.<sup>1</sup> So says the contract [1].<sup>a</sup></p>')
})

it('leaves code with dollars as it is', () => {
  const sql = 'CREATE FUNCTION plus(a int, b int) RETURNS int AS $$\nBEGIN\n  RETURN a + b;\nEND;\n$$ LANGUAGE plpgsql;'
  const { text, html } = copyOf(`\`\`\`sql\n${sql}\n\`\`\`\n\nDie Nummer zeigt \`echo $$\`, beendet wird mit \`kill -9 $$\`. Es gilt $$a^2$$.\n\n    echo $$\n    kill -9 $$`)
  expect(text).toBe(`${sql}\n\nDie Nummer zeigt echo $$, beendet wird mit kill -9 $$. Es gilt a^2.\n\necho $$\nkill -9 $$`)
  expect(html).toContain(`<pre>${sql}</pre>`)
  expect(html).toContain('<code>kill -9 $$</code>. Es gilt <code>a^2</code>')
})

it('takes a chart as its table and never brings elements from the answer', () => {
  const { text, html } = copyOf('```chart\n{"type":"bar","title":"Kosten","unit":"€","labels":["Mai","Juni"],"series":[{"name":"","values":[5,7]}]}\n```\n\n<b onclick="x()">a</b> & [x](javascript:alert)')
  expect(text).toBe('Kosten\nMai\t5\u00a0€\nJuni\t7\u00a0€\n\na & x')
  expect(html).not.toMatch(/onclick|javascript/)
  expect(html).toContain('a &amp; x')
})

it('puts both on the clipboard', async () => {
  const written: Record<string, Blob>[] = []
  vi.stubGlobal('ClipboardItem', class { constructor(items: Record<string, Blob>) { written.push(items) } })
  vi.stubGlobal('navigator', { clipboard: { write: async () => undefined, writeText: async () => { throw new Error('not this way') } } })
  expect(await copyText('Text', '<p>Text</p>')).toBe(true)
  expect(Object.keys(written[0])).toEqual(['text/plain', 'text/html'])
  expect(await written[0]['text/html'].text()).toBe('<p>Text</p>')
  vi.unstubAllGlobals()
})
