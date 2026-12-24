import { expect, it, vi } from 'vitest'
import { fileFromAnswer, fileText, openFile, propose, readFile } from './codeFiles'
import { request } from '../api/client'

vi.mock('../api/client', () => ({ request: vi.fn() }))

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
