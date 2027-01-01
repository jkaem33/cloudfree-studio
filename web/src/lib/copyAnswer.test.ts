// @vitest-environment jsdom
import { expect, it, vi } from 'vitest'
import { copyText } from '../components/ui'
import { copyOf } from './copyAnswer'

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
2. Zweiter Punkt[1]

Posten\tBetrag
Miete\t600 €

Liebe Nutzer*innen

Sehr geehrte Damen,
**kein** Fett

Es gilt a^2 + b^2.

[1] Eine Fußnote.`)
  expect(html).toContain('<h2>Kosten</h2><p>Das kostet <strong>5 €</strong> und <em>etwas</em> Zeit')
  expect(html).toContain('<a href="https://beispiel.de/seite">Beispiel</a>')
  expect(html).toMatch(/<th [^>]*>Posten<\/th>.*<td [^>]*>600 €<\/td>/)
  expect(html).toContain('<ol><li>Erster Punkt<ul><li>Unterpunkt mit <code>code</code></li><li>☑ erledigt</li></ul></li>')
  expect(copyOf('1. [x] eins\n\n2. [ ] zwei').html).toBe('<ol><li><p>☑ eins</p></li><li><p>☐ zwei</p></li></ol>')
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
