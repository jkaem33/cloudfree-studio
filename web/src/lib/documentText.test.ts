import { expect, it } from 'vitest'
import { textBlocks } from './documentText'

it('takes headings, lists and tables from the text of a document, and nothing else for a sign', () => {
  const text = [
    '# Lease', '', '- Cellar', '', '  - Shelf', '', '- Parking', 'space 12', '', '| Item | Sum |', '| Rent | 840,50 € |  |', '',
    '*Place*, _date_', '# 12 is the house', '', '1. No list', '', '#hash', '', '- ', '', '|',
  ].join('\n')
  expect(textBlocks(text)).toEqual([
    { kind: 'heading', level: 1, text: 'Lease' },
    { kind: 'list', items: [{ depth: 0, text: 'Cellar' }, { depth: 1, text: 'Shelf' }, { depth: 0, text: 'Parking\nspace 12' }] },
    { kind: 'table', rows: [['Item', 'Sum'], ['Rent', '840,50 €', '']] },
    { kind: 'text', text: '*Place*, _date_\n# 12 is the house' },
    { kind: 'text', text: '1. No list' },
    { kind: 'text', text: '#hash' },
    { kind: 'text', text: '- ' },
    { kind: 'text', text: '|' },
  ])
  expect(textBlocks('| a |\n\n| b |')).toHaveLength(2)
  expect(textBlocks('')).toEqual([])
})
