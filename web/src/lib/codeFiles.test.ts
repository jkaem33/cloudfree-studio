import { expect, it, vi } from 'vitest'
import { fileFromAnswer, fileText, openFile, partsOf, propose, readFile } from './codeFiles'
import { addState, before, type CodeState } from './codeStates'
import { ApiError, request } from '../api/client'

vi.mock('../api/client', async original => ({ ...await original<typeof import('../api/client')>(), request: vi.fn() }))

const signal = new AbortController().signal
const block = (from: string, to: string) => `<<<<<<< SEARCH\n${from}\n=======\n${to}\n>>>>>>> REPLACE`
/** The model answers one after the other; returns what it was asked. */
function answers(...list: (string | Error)[]) {
  const asked: { instruction: string; text: string }[] = []
  vi.mocked(request).mockReset().mockImplementation(async (_path, init) => {
    asked.push(JSON.parse(String(init!.body)))
    const next = list.shift()
    if (next instanceof Error || next === undefined) throw next ?? Error('asked too often')
    return Response.json({ text: next })
  })
  return asked
}

it('takes the file out of a code fence', () => {
  expect(fileFromAnswer('```ts\nlet a = 2\n```', 'let a = 1\n')).toBe('let a = 2\n')
  expect(fileFromAnswer('let a = 2', 'let a = 1')).toBe('let a = 2')
  expect(fileFromAnswer('a\r\nb', 'x\ny\n')).toBe('a\nb\n')
  // a Markdown file that begins with a fence keeps it
  expect(fileFromAnswer('```\ncode\n```', '```\nold\n```')).toBe('```\ncode\n```')
})

it('works with one line end and saves the one the file came with', () => {
  const file = openFile('a.bat', 'x\r\ny\r\nz\n')
  expect(file.text).toBe('x\ny\nz\n')
  // untouched: byte for byte, also with mixed line ends; changed: the more frequent one
  expect(fileText(file)).toBe('x\r\ny\r\nz\n')
  expect(fileText({ ...file, text: 'x\nnew\n' })).toBe('x\r\nnew\r\n')
  expect(fileText({ ...openFile('a.sh', 'x\ny\n'), text: 'x\n' })).toBe('x\n')
  expect(fileText({ ...openFile('old', 'x\ry\r'), text: 'x\n' })).toBe('x\r')
  expect(fileText({ ...openFile('new', ''), text: 'x\n' })).toBe('x\n')
})

it('gives an untouched file back byte for byte, or does not open it', async () => {
  const mark = [0xef, 0xbb, 0xbf]
  const bytes = (text: string) => [...new TextEncoder().encode(text)]
  const open = async (data: number[]) => openFile('a.ps1', await readFile(new File([new Uint8Array(data)], 'a.ps1')))
  const file = await open([...mark, ...bytes('echo Grüße\r\n')])
  expect(file.text).toBe('echo Grüße\n')
  expect(bytes(fileText(file))).toEqual([...mark, ...bytes('echo Grüße\r\n')])
  expect(bytes(fileText({ ...file, text: 'x\n' }))).toEqual([...mark, ...bytes('x\r\n')])
  expect(bytes(fileText(await open(bytes('ü\n'))))).toEqual(bytes('ü\n'))
  // Windows-1252
  await expect(open([0x47, 0x72, 0xfc, 0xdf, 0x65])).rejects.toThrow('a.ps1 is not a text file in UTF-8')
})

it('asks on until a long file is complete, and never returns half a file', async () => {
  const mock = vi.mocked(request)
  const file = openFile('a.py', 'a = 1\n')
  mock.mockResolvedValueOnce(Response.json({ text: 'a = 1', truncated: true }))
  mock.mockResolvedValueOnce(Response.json({ text: 'a = 1\nb = 2', truncated: false }))
  expect(await propose(file, 'add b', new AbortController().signal)).toBe('a = 1\nb = 2\n')
  expect(JSON.parse(String(mock.mock.calls[1][1]!.body)).so_far).toBe('a = 1')
  mock.mockImplementation(async () => Response.json({ text: 'a', truncated: true }))
  await expect(propose(file, 'add b', new AbortController().signal)).rejects.toThrow('a.py')
})

it('takes only the changed places, and asks again with the reason when they do not fit', async () => {
  const file = openFile('a.py', 'a = 1\nb = 1\n')
  answers('Here:\n' + block('a = 1', 'a = 2'))
  expect(await propose(file, 'use 2', signal)).toBe('a = 2\nb = 1\n')
  const asked = answers(block('c = 1', 'c = 2'), block('b = 1', 'b = 2'))
  expect(await propose(file, 'use 2', signal)).toBe('a = 1\nb = 2\n')
  expect(asked[1].instruction).toContain('not in the file')
  answers('NO CHANGES')
  expect(await propose(file, 'use 2', signal)).toBe(file.text)
})

it('takes the whole small file from a model that cannot do places, but not of a large one', async () => {
  const asked = answers('I would change a.', 'Sure!', 'Done.', '```\na = 2\n```')
  expect(await propose(openFile('a.py', 'a = 1\n'), 'use 2', signal)).toBe('a = 2\n')
  expect(asked[3].instruction).toContain('complete new contents')
  answers('x', 'x', 'x')
  await expect(propose(openFile('big.py', 'line\n'.repeat(4000)), 'use 2', signal)).rejects.toThrow('big.py')
})

it('writes an empty file from nothing', async () => {
  const asked = answers('```html\n<p>\n```')
  expect(await propose(openFile('a.html', ''), 'a page', signal)).toBe('<p>')
  expect(asked[0].text).toBe('(The file is empty.)')
})

it('reads a long file in parts, smaller ones if the model has less room', async () => {
  const text = Array.from({ length: 9000 }, (_, i) => `row ${i} = 0`).join('\n')
  const parts = partsOf(text, 40_000)
  expect(parts.join('')).toBe(text)
  expect(parts).toHaveLength(3)
  const asked = answers('NO CHANGES', block('row 5000 = 0', 'row 5000 = 1'), 'NO CHANGES')
  expect(await propose(openFile('a.txt', text), 'change', signal)).toBe(text.replace('row 5000 = 0', 'row 5000 = 1'))
  expect(asked[1].instruction).toContain('part 2 of 3')
  const again = answers(new ApiError(400, 'too long'), ...Array(12).fill('NO CHANGES'))
  const steps: string[] = []
  await propose(openFile('a.txt', text), 'change', signal, { part: (n, of) => steps.push(`${n}/${of}`) })
  expect(again.length).toBeGreaterThan(5)
  expect(steps.at(-1)).toMatch(/^(\d)\/\1$/)
  expect(partsOf('x'.repeat(100), 10)).toEqual(['x'.repeat(100)])
  expect(partsOf('aaaa\naaa\n\nbbb\nb', 12)).toEqual(['aaaa\naaa\n\n', 'bbb\nb'])
})

it('corrects a proposal by the comments of the person', async () => {
  const file = { ...openFile('a.py', 'a = 1\nb = 1\n'), proposal: 'a = 2\nb = 1\n' }
  const asked = answers(block('a = 2', 'a = 3'))
  const comments = [{ side: 'new' as const, line: 1, quote: 'a = 2', text: 'rather 3' }]
  expect(await propose(file, 'use 2', signal, { base: file.proposal, comments })).toBe('a = 3\nb = 1\n')
  expect(asked[0].text).toBe(file.proposal)
  expect(asked[0].instruction).toContain('"a = 2": rather 3')
})

it('keeps the state before every change, up to a limit', () => {
  const files = ['one', 'two'].map(name => openFile(name, name + ' now'))
  let states: CodeState[] = addState([], { at: '', task: 'first', files: [{ name: 'one', text: 'one old' }] })
  states = addState(states, { at: '', task: 'second', files: [{ name: 'one', text: 'one later' }, { name: 'two', text: 'two now' }, { name: 'closed', text: 'x' }] })
  expect(before(states, 1, files)).toEqual([{ name: 'one', before: 'one now', after: 'one old' }])
  expect(before(states, 2, files)).toEqual([{ name: 'one', before: 'one now', after: 'one later' }])
  for (let i = 0; i < 60; i++) states = addState(states, { at: '', task: '', files: [] })
  expect(states).toHaveLength(50)
  expect(states.at(-1)!.id).toBe(62)
  expect(addState(states, { at: '', task: '', files: [{ name: 'one', text: 'x'.repeat(21_000_000) }] })).toHaveLength(1)
})
