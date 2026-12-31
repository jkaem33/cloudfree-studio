// @vitest-environment jsdom
import { renderToString } from 'katex'
import { describe, expect, it } from 'vitest'
import { remarkMathPlugins } from './mathPlugins'
import { addTable, breakLine, changeTable, eraseBeside, nextCell, setLine, setList, tickNewItem, tidy } from './richCommands'
import { isMarkdown, markdownOf, parser, RichPage, undrawn, wordsIn } from './richText'

const parse = parser(remarkMathPlugins)
function page(text: string) {
  const page = new RichPage(document.createElement('div'), parse)
  page.show(text)
  return page
}
/** The page with every block written anew, as if each had been changed. */
const anew = (text: string) => markdownOf(page(text).root.childNodes)

const LETTER = `# Kündigung

Sehr geehrte Frau **Klein**,

hiermit kündige ich den Vertrag *Nr. 4711* zum ~~30.04.~~ 31.05.2026 [W1]. Mehr unter https://example.org/a_b und [hier](https://example.org/x?a=1&b=2 "Titel").
Das ist dieselbe Zeile.

* Schlüssel
* Zähler
    1. Strom
    2. Gas

- [x] Angebot
- [ ] Bank

| Posten | Betrag |
| :-- | --: |
| Miete | 600 € |
| Zeile<br>zwei | a \\| b |

> Zitat

---

\`\`\`python
print("*")
\`\`\`

Formel \\(x^2\\) und $$y$$.[^1]

$$
a = b
$$

[^1]: Eine Fußnote.

[ref]: https://example.org
`

describe('an answer on the page', () => {
  it('keeps stars in words and the numbers of dates', () => {
    const text = 'Alle Nutzer*innen und Bürger*innen:\n\n14. Mai: Abfahrt\n16. Mai: Rückkehr'
    const one = page(text)
    expect(one.root.querySelector('em')).toBeNull()
    expect([...one.root.querySelectorAll('li')].map((li) => li.value)).toEqual([14, 16])
    expect(anew(text).replace(/\\/g, '')).toBe(text)
    one.root.querySelector('li')!.after(one.root.querySelector('li')!.cloneNode(true))
    expect(markdownOf(one.root.childNodes)).toContain('14. Mai: Abfahrt\n15. Mai: Abfahrt\n16. Mai')
  })
  it('stays the same to the letter where nobody wrote', () => {
    for (const text of [LETTER, '\n\nText\n\n\n', 'Eins\n## Zwei\nDrei', '', '1. a\n\n2. b\n', '```\nohne Ende', '- a\n\n      code\n\n- b', '<b>x</b>\n\n<!-- y -->', 'a\\\nb  \nc', '50 $ und 60 $, 3 * 4 * 5']) {
      expect(page(text).read()).toBe(text)
    }
  })

  it('shows a note beside a formula as a note', () => {
    const { root } = page('Das sind $x^2$ Euro.[^1]\n\n[^1]: Ohne Strom.')
    expect(root.querySelector('p')!.textContent).toBe('Das sind  Euro.1')
    expect(root.querySelectorAll('p')).toHaveLength(2)
  })

  it('changes only the block that was written in', () => {
    const one = page(LETTER)
    one.root.querySelector('h1')!.textContent = 'Kündigung der Wohnung'
    expect(one.read()).toBe(LETTER.replace('# Kündigung', '# Kündigung der Wohnung'))
    one.root.querySelectorAll('td')[1].textContent = '650 €'
    expect(one.read()).toBe(LETTER.replace('# Kündigung', '# Kündigung der Wohnung').replace(/\| Posten[\s\S]*?b \|\n/,
      '| Posten | Betrag |\n| :--- | ---: |\n| Miete | 650 € |\n| Zeile<br>zwei | a \\| b |\n'))
    one.root.querySelector('h1')!.textContent = 'Kündigung'
    one.root.querySelectorAll('td')[1].textContent = '600 €'
    expect(one.read()).toBe(LETTER)
  })

  it('writes every block so that it means the same', () => {
    const again = anew(LETTER)
    expect(again).toContain('**Klein**')
    expect(again).toContain('*Nr. 4711* zum ~~30.04.~~ 31.05.2026 [W1]. Mehr unter https://example.org/a_b und [hier](https://example.org/x?a=1&b=2).')
    expect(again).toContain('- Schlüssel\n- Zähler\n  1. Strom\n  2. Gas')
    expect(again).toContain('- [x] Angebot\n- [ ] Bank')
    expect(again).toContain('```python\nprint("*")\n```')
    expect(again).toContain('Formel $$x^2$$ und $$y$$.[^1]')
    expect(again).toContain('$$\na = b\n$$\n\n[^1]: Eine Fußnote.\n\n[ref]: https://example.org')
    expect(anew(again).replace('Gas\n- [x]', 'Gas\n\n- [x]')).toBe(again) // two lists in a row become one
  })

  it('keeps signs that would mean something in Markdown', () => {
    for (const words of ['2*3*4', '# kein Titel', '1. März', '- 5 Grad', '<b>fett</b>', '[a](b)', 'a_b_ c', '`x`', '$x^2$', '&amp;', '---', '**x**', '| a | b |', '> 3 Tage', '~a~ b ~~c~~', '[ ] offen', 'C:\\_neu\\*']) {
      const one = page('Text')
      one.root.firstChild!.textContent = words
      expect(page(one.read()).root.textContent, one.read()).toBe(words)
      const list = page('- a\n- b')
      list.root.querySelector('li')!.textContent = words
      expect(page(list.read()).root.querySelector('li')!.textContent, list.read()).toBe(words)
      const cell = page('| a |\n|---|\n| b |')
      cell.root.querySelector('td')!.textContent = words
      expect(page(cell.read()).root.querySelector('td')!.textContent, cell.read()).toBe(words)
    }
  })

  it('takes what browsers write and what comes from other programs', () => {
    const from = (html: string) => {
      const box = document.createElement('div')
      box.innerHTML = html
      return markdownOf(box.childNodes)
    }
    expect(from('<p>Ein <b>fettes </b>Wort</p><div>und<br></div><p><br></p>')).toBe('Ein **fettes** Wort\n\nund')
    expect(from('<p><b>eins</b> <b>zwei</b><b><i> drei</i></b></p>')).toBe('**eins zwei *drei***')
    expect(from('<p><b>Ende <code>a</code> mit <a href="https://b.de">Link</a></b> da</p>')).toBe('**Ende `a` mit [Link](https://b.de)** da')
    expect(from('<ol><li>a</li><ul><li>b</li></ul></ol>')).toBe('1. a\n   - b')
    expect(from('<b style="font-weight:normal"><h2>Titel</h2><p style="x"><span style="font-weight:700">fett</span></p></b>')).toBe('## Titel\n\n**fett**')
    expect(from('<style>p{}</style><p class="MsoNormal">Text<o:p></o:p></p><ul><li><p>a</p></li><ul><li>b</li></ul></ul>')).toBe('Text\n\n- a\n  - b')
    expect(from('<a href="javascript:x">a</a> <a href="https://b.de">b</a> <a href="https://c.de">https://c.de</a>')).toBe('a [b](https://b.de) https://c.de')
    expect(from('<table><tr><td>a</td><td><p>b</p><p>c</p></td></tr><tr><td>d</td></tr></table>')).toBe('| a | b<br>c |\n| --- | --- |\n| d |  |')
  })

  it('takes formulas from the clipboard, also where the browser took their source away', () => {
    const from = (html: string) => {
      const box = document.createElement('div')
      box.innerHTML = html
      return markdownOf(box.childNodes)
    }
    const mathml = (tex: string, annotation: boolean) => {
      const box = document.createElement('div')
      box.innerHTML = renderToString(tex, { throwOnError: true })
      if (!annotation) box.querySelector('annotation')!.replaceWith()
      return box
    }
    const signs = (tex: string) => mathml(tex, false).querySelector('math')!.outerHTML.replace(/<\/?mrow>/g, '')
    expect(from(`<p>Das sind ${mathml('\\frac{1064{,}60}{24}', true).innerHTML} Euro</p>`)).toBe('Das sind $$\\frac{1064{,}60}{24}$$ Euro')
    for (const tex of ['\\frac{1064{,}60}{24} \\approx 44{,}36', '\\bar{x} = \\frac{1}{n} \\sum_{i=1}^{n} x_i', 'x_{1,2} = \\frac{-b \\pm \\sqrt{b^2-4ac}}{2a}', '\\sqrt[3]{8} \\cdot \\sin(\\alpha)', '20\\% \\text{ von } A']) {
      const back = from(mathml(tex, false).innerHTML).slice(2, -2)
      expect(signs(back), back).toBe(signs(tex))
    }
    expect(from('<p>25 m<sup>2</sup>, H<sub>2</sub>O<sup><a href="https://a.de/1#x-fn-1">1</a></sup></p>')).toBe('25 m², H₂O¹')
  })

  it('leaves an address alone when other signs in the paragraph need a backslash', () => {
    for (const address of ['http://a.de/b_c_d', 'www.a.de/b_c*d', 'me_x_y@a.de']) {
      const one = page('Der **Überblick**.')
      one.root.firstChild!.appendChild(document.createTextNode(` *x* ${address}`))
      expect(one.read()).toBe(`Der **Überblick**. \\*x\\* ${address}`)
    }
  })

  it('copies a passage with a formula and code so that it comes back as it was', () => {
    const text = '> Zitat\n\nDie Formel $$E = mc^2$$ gilt.[^1]\n\n```js\nlet a = 1\n```\n\n[^1]: Einstein.'
    const { root } = page(text)
    // as the chat draws them: with blocks
    for (const el of root.querySelectorAll('[data-draw]')) el.innerHTML = '<span><div class="md"><p>gezeichnet</p></div></span>'
    const before = root.innerHTML
    const range = document.createRange()
    range.selectNodeContents(root)
    const redraw = undrawn(root, range)
    expect(root.textContent).toBe('ZitatDie Formel E = mc^2 gilt.1let a = 11 Einstein.')
    const copied = root.innerHTML
    redraw()
    expect(root.innerHTML).toBe(before)
    expect(markdownOf(new DOMParser().parseFromString(copied, 'text/html').body.childNodes)).toBe(text)
  })

  it('leaves no empty quote behind', () => {
    const one = page('eins\n\n> zwei')
    one.root.querySelector('blockquote p')!.replaceChildren(document.createElement('br'))
    expect(one.read()).toBe('eins')
  })

  it('tells an answer from the button "Copy" from plain text', () => {
    for (const text of ['## Titel\n\nText', 'Ein **fettes** Wort', '- a\n- b', '| a |\n|---|\n| b |', '```js\n1\n```', '[Link](https://a.de)']) expect(isMarkdown(text), text).toBe(true)
    for (const text of ['Anna Beispiel\nHauptstr. 5\n50667 Köln', '3 * 4 * 5 = 60', 'https://a.de', 'datei_mit_strichen_da', 'a < b und c > d', '    eingerückt']) expect(isMarkdown(text), text).toBe(false)
  })

  it('finds a marked part in the source, and the place of a part on the page', () => {
    const text = 'Ein **fettes Wort** steht hier.\n\n- eins\n- zwei \\* drei\n\n| a | b |\n|---|---|\n| c | d |'
    const one = page(text)
    const texts = (root: Node): Text[] => root.nodeType === 3 ? [root as Text] : [...root.childNodes].flatMap(texts)
    const marked = (from: string, to: string) => {
      const all = texts(one.root)
      const [first, last] = [all.find((t) => t.data.includes(from))!, all.find((t) => t.data.includes(to))!]
      const range = document.createRange()
      range.setStart(first, first.data.indexOf(from))
      range.setEnd(last, last.data.indexOf(to) + to.length)
      const found = one.sourceOf(range, text)!
      expect(one.rangeOf(...found, text)!.toString()).toContain(from)
      return text.slice(...found)
    }
    expect(marked('Wort', 'Wort')).toBe('Wort')
    expect(marked('Wort', 'steht')).toBe('**fettes Wort** steht')
    expect(marked('hier', 'eins')).toBe('hier.\n\n- eins')
    expect(marked('drei', 'drei')).toBe('drei')
    expect(marked('zwei', 'drei')).toBe('zwei \\* drei')
    expect(marked('d', 'd')).toBe('d')
    expect(wordsIn('## Titel\n\nEin **fettes** Wort\n- eins\n- zwei')).toBe('Titel Ein fettes Wort eins zwei')
  })
})

describe('the buttons of the page', () => {
  const words = (root: Node): Text[] => root.nodeType === 3 ? [root as Text] : [...root.childNodes].flatMap(words)
  const select = (root: Node, from: string, to = from) => {
    const range = document.createRange()
    range.setStart(words(root).find((t) => t.data.includes(from))!, 0)
    const end = words(root).find((t) => t.data.includes(to))!
    range.setEnd(end, end.length)
    return range
  }

  it('makes headings and lists of what is selected, and plain text again', () => {
    const one = page('eins\n\nzwei\n\ndrei')
    const range = setLine(one.root, select(one.root, 'zwei'), 'h2')
    expect(range.toString()).toBe('zwei')
    expect(one.read()).toBe('eins\n\n## zwei\n\ndrei')
    expect(setList(one.root, select(one.root, 'eins', 'zwei'), 'ul').toString()).toBe('einszwei')
    expect(one.read()).toBe('- eins\n- zwei\n\ndrei')
    setList(one.root, select(one.root, 'eins'), 'ol')
    expect(one.read()).toBe('1. eins\n2. zwei\n\ndrei')
    setList(one.root, select(one.root, 'eins'), 'ol')
    expect(one.read()).toBe('eins\n\n1. zwei\n\ndrei')
  })

  it('leaves the paragraph out that a triple click only touches', () => {
    const { root } = page('eins\n\nzwei')
    const range = select(root, 'eins')
    range.setEnd(root.lastChild!, 0)
    expect(tidy(root, range).toString()).toBe('eins')
    setLine(root, range, 'h1')
    expect(root.innerHTML).toBe('<h1>eins</h1><p>zwei</p>')
  })

  it('begins a new line inside a paragraph, an item and a cell', () => {
    const type = (text: string, word: string, offset: number) => {
      const one = page(text)
      const range = select(one.root, word)
      range.setStart(range.startContainer, offset)
      range.collapse(true)
      const at = breakLine(range)
      at.insertNode(document.createTextNode('neu'))
      return one.read()
    }
    expect(type('Nur ein Satz.', 'Nur', 13)).toBe('Nur ein Satz.\\\nneu')
    expect(type('Nur **ein** Satz.', 'Nur', 3)).toBe('Nur\\\nneu **ein** Satz.')
    expect(type('**Mehr** unter https://a.de/b_c', 'https', 16)).toBe('**Mehr** unter https://a.de/b_c  \nneu')
    expect(type('- eins\n  - zwei', 'eins', 4)).toBe('- eins\\\n  neu\n  - zwei')
    expect(type('| a |\n| --- |\n| b |', 'b', 1)).toBe('| a |\n| --- |\n| b<br>neu |')
    // a break at the end shows only with something below it
    const one = page('eins\n\nzwei')
    const end = select(one.root, 'eins')
    end.collapse()
    breakLine(end)
    breakLine(select(one.root, 'zwei'))
    expect(one.root.innerHTML).toBe('<p>eins<br><br></p><p><br>zwei</p>')
  })

  it('gives a new item of a checklist its box', () => {
    const one = page('- [x] eins')
    const item = document.createElement('li')
    item.append('zwei')
    one.root.querySelector('ul')!.append(item)
    tickNewItem(select(one.root, 'zwei'))
    expect(one.read()).toBe('- [x] eins\n- [ ] zwei')
  })

  it('takes away only the code or the line beside the cursor', () => {
    const one = page('eins\n\n```\nx\n```\n\nzwei\n\n| a |\n|---|\n| b |\n\ndrei')
    const at = (word: string, end = false) => {
      const range = select(one.root, word)
      range.collapse(!end)
      return range
    }
    expect(eraseBeside(one.root, at('eins'), true)).toBeNull()
    expect(eraseBeside(one.root, at('eins', true), false)).not.toBeNull()
    expect(one.read()).toBe('eins\n\nzwei\n\n| a |\n|---|\n| b |\n\ndrei')
    expect(eraseBeside(one.root, at('zwei'), true)).toBeNull() // the browser joins the two paragraphs
    expect(eraseBeside(one.root, at('drei'), true)!.startContainer.textContent).toBe('b')
  })

  it('makes tables and changes their rows and columns', () => {
    const one = page('eins')
    let at = addTable(one.root, select(one.root, 'eins'))
    const write = (word: string) => at.startContainer.appendChild(document.createTextNode(word))
    write('Name')
    at = nextCell(at, 'on')!
    write('Preis')
    at = changeTable(at, 'addColumn')
    write('Ort')
    at = nextCell(at, 'down')!
    write('Ulm')
    at = changeTable(at, 'addRow')
    at = changeTable(at, 'dropRow')
    at = changeTable(at, 'dropRow')
    expect(one.read()).toBe('eins\n\n| Name | Preis | Ort |  |\n| --- | --- | --- | --- |\n|  |  | Ulm |  |')
    for (let i = 0; i < 4; i++) at = changeTable(at, 'dropColumn')
    expect(one.read()).toBe('eins')
    expect(nextCell(at, 'on')).toBeNull()
  })
})
