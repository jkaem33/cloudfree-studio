import { expect, it } from 'vitest'
import { changedName, forModel, formatOf, fromModel } from './batchFiles'

const file = (name: string) => ({ name, before: '', after: '' })

it('names every result after its file, also two of the same name', () => {
  const taken = new Set<string>()
  expect(['Letter.docx', 'letter.DOCX', 'Bill.pdf', 'a.b.md'].map(name => changedName(file(name), 'same', taken)))
    .toEqual(['Letter (changed).docx', 'letter (changed) 2.docx', 'Bill (changed).docx', 'a.b (changed).md'])
  expect(formatOf(file('Bill.pdf'), 'txt')).toBe('txt')
})

it('gives the model the tables of a Word file as tables and the lines of a PDF as paragraphs', () => {
  expect(forModel('a.docx', 'Rent\n\n| Item | Sum |\n| Flat | 900 | monthly |\n\nBye')).toBe('Rent\n\n| Item | Sum |  |\n| --- | --- | --- |\n| Flat | 900 | monthly |\n\nBye')
  expect(forModel('a.docx', '| only one row |')).toBe('| only one row |')
  const line = 'The tenant takes good care of the flat and tells the landlady about every damage as'
  expect(forModel('a.pdf', `Contract\n${line}\nsoon as possible.`)).toBe(`Contract\n\n${line} soon as possible.`)
  // a text file is what it is
  expect(forModel('a.txt', '| a |\r\n| b |')).toBe('| a |\n| b |')
})

it('takes the fence around a text file away and keeps its last line end', () => {
  expect(fromModel('a.csv', '```csv\na;b\n```', 'x;y\n')).toBe('a;b\n')
  expect(fromModel('a.docx', '```\na\n```', 'x\n')).toBe('```\na\n```')
})
