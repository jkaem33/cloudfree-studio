/**
 * An answer for the clipboard: as a page for Word and mails, and as text without the signs of Markdown for everything
 * else. Both come from the same reading of the answer, the one the chat shows.
 */
import { getLang } from '../i18n'
import { parseChart, withUnit, type ChartSpec } from './chart'
import { plainChoices } from './choice'
import { tooMuchMarkdown } from './markdownBlocks'
import { normalizeMath } from './math'
import { parser, type Md } from './richText'
import { writtenNumbers } from './writtenAs'

export interface Copy {
  html: string
  text: string
}

const OUTSIDE = /^(https?:\/\/|mailto:)/i
const esc = (text: string) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
const join = (parts: Copy[], between = ''): Copy => ({ html: parts.map((p) => p.html).join(''), text: parts.map((p) => p.text).join(between) })
const inside = (tag: string, { html, text }: Copy, attributes = ''): Copy => ({ html: `<${tag}${attributes}>${html}</${tag}>`, text })
/** Word and mail programs draw no lines of their own. */
const CELL = ' style="border:1px solid #999;padding:4px 8px;text-align:left;vertical-align:top"'

/** A formula has no signs to read once its dollars are gone; its own stay, so it counts as code. */
const formulas = (text: string) => {
  const read = normalizeMath(text)
  return read.includes('$$') ? read.replace(/(^|[^`])\$\$\s*([^`]+?)\s*\$\$/g, (_, before: string, body: string) => `${before}\`${body.replace(/\s+/g, ' ')}\``) : text
}

function table(rows: Copy[][], head = true): Copy {
  return {
    html: `<table style="border-collapse:collapse">${rows.map((row, i) => `<tr>${row.map((cell) => inside(head && !i ? 'th' : 'td', cell, CELL).html).join('')}</tr>`).join('')}</table>`,
    text: rows.map((row) => row.map((cell) => cell.text.replace(/[\n\t ]+/g, ' ')).join('\t')).join('\n'),
  }
}

function chart({ title, unit, labels, series }: ChartSpec): Copy {
  const cell = (value: string): Copy => ({ html: esc(value), text: value })
  const names = series.some((one) => one.name)
  const rows = table([...(names ? [[cell(''), ...series.map((one) => cell(one.name))]] : []), ...labels.map((label, i) => [cell(label), ...series.map((one) => cell(withUnit(one.values[i], unit, getLang())))])], names)
  return title ? join([inside('p', cell(title)), rows], '\n') : rows
}

export function copyOf(answer: string): Copy {
  const source = formulas(plainChoices(answer))
  if (tooMuchMarkdown(source)) return { html: '', text: answer }

  const line = (nodes: Md[] = []): Copy => join(nodes.map((node): Copy => {
    const value = node.value ?? ''
    switch (node.type) {
      case 'text': return { html: esc(value), text: value }
      case 'inlineCode': return inside('code', { html: esc(value), text: value })
      case 'strong': return inside('strong', line(node.children))
      case 'emphasis': return inside('em', line(node.children))
      case 'delete': return inside('s', line(node.children))
      case 'break': return { html: '<br>', text: '\n' }
      case 'html': return /^<br\s*\/?>$/i.test(value) ? { html: '<br>', text: '\n' } : { html: '', text: '' }
      case 'footnoteReference': return { html: `<sup>${esc(node.label ?? '')}</sup>`, text: `[${node.label ?? ''}]` }
      case 'link': {
        const label = line(node.children)
        if (!OUTSIDE.test(node.url ?? '')) return label
        const bare = node.url!.replace(/^mailto:/i, '')
        const same = [bare, bare.replace(/^https?:\/\//i, '')].some((url) => url.replace(/\/$/, '') === label.text.replace(/\/$/, ''))
        return { html: `<a href="${esc(node.url!)}">${label.html}</a>`, text: same ? label.text : `${label.text} (${bare})` }
      }
      default: return node.children ? line(node.children) : { html: esc(node.alt ?? value), text: node.alt ?? value }
    }
  }))

  const indent = (text: string, mark: string) => mark + text.replace(/\n(?!\n|$)/g, `\n${' '.repeat(mark.length)}`)
  const block = (node: Md): Copy => {
    const children = node.children ?? []
    switch (node.type) {
      case 'paragraph': return inside('p', line(children))
      case 'heading': return inside(`h${node.depth}`, line(children))
      case 'blockquote': return inside('blockquote', join(children.map(block), '\n\n'))
      case 'thematicBreak': return { html: '<hr>', text: '' }
      case 'footnoteDefinition': return { html: `<p><sup>${esc(node.label ?? '')}</sup> ${join(children.map(block)).html.replace(/^<p>|<\/p>$/g, '')}</p>`, text: `[${node.label ?? ''}] ${join(children.map(block), '\n').text}` }
      case 'code': {
        const drawn = node.lang?.toLowerCase() === 'chart' ? parseChart(node.value ?? '') : null
        return drawn ? chart(drawn) : { html: `<pre>${esc(node.value ?? '')}</pre>`, text: node.value ?? '' }
      }
      case 'table': return table(children.map((row) => (row.children ?? []).map((cell) => line(cell.children))))
      case 'list': {
        const numbers = writtenNumbers(node, source)
        const loose = children.some((item) => item.spread) || node.spread
        const items = children.map((item, i): Copy => {
          const tick = item.checked == null ? '' : item.checked ? '☑ ' : '☐ '
          const parts = (item.children ?? []).map((child) => (child.type === 'paragraph' && !loose ? line(child.children) : block(child)))
          const body = join(parts, loose ? '\n\n' : '\n')
          const number = numbers?.[i] ?? (node.start ?? 1) + i
          return { html: `<li${numbers ? ` value="${number}"` : ''}>${tick}${body.html}</li>`, text: indent(tick + body.text, node.ordered ? `${number}. ` : '- ') }
        })
        return inside(node.ordered ? 'ol' : 'ul', join(items, loose ? '\n\n' : '\n'), node.ordered && node.start != null && node.start !== 1 ? ` start="${node.start}"` : '')
      }
      default: return node.children ? join(children.map(block), '\n\n') : { html: '', text: '' } // definitions, HTML
    }
  }
  const blocks = (parser()(source).children ?? []).map(block)
  return { html: join(blocks).html, text: blocks.map((one) => one.text).filter(Boolean).join('\n\n').trim() }
}
