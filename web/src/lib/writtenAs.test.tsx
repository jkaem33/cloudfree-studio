import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import cases from './writtenAs.cases.json'
import { Markdown } from '../components/Markdown'

const html = (text: string, streaming = false) => renderToStaticMarkup(<Markdown text={text} streaming={streaming} />)
  .replace(/^<div class="md">|<\/div>$/g, '').replace(/<\/?p>|\n/g, '')

// the server reads the same list (test_markdown_html.py)
it.each(cases as [string, string][])('%s', (text, expected) => {
  expect(html(text)).toBe(expected)
  expect(html(text, true)).toBe(expected)
})
