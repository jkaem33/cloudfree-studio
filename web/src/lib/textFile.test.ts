import { expect, it } from 'vitest'
import { plainEnds, readText, withLineEnds, writeText, type Encoding } from './textFile'

const TEXT = 'Größe: 5 €\r\n„März“'
const BYTES: [Encoding, number[]][] = [
  ['utf-8', [...new TextEncoder().encode(TEXT)]],
  ['utf-8-sig', [0xef, 0xbb, 0xbf, ...new TextEncoder().encode(TEXT)]],
  ['utf-16le', [0xff, 0xfe, ...[...TEXT].flatMap(sign => [sign.charCodeAt(0) & 255, sign.charCodeAt(0) >> 8])]],
  ['utf-16be', [0xfe, 0xff, ...[...TEXT].flatMap(sign => [sign.charCodeAt(0) >> 8, sign.charCodeAt(0) & 255])]],
  ['windows-1252', [...TEXT].map(sign => ({ '€': 0x80, '„': 0x84, '“': 0x93 })[sign] ?? sign.charCodeAt(0))],
]

it.each(BYTES)('reads %s and writes the same file again', (encoding, bytes) => {
  expect(readText(Uint8Array.from(bytes).buffer)).toEqual({ text: TEXT, encoding })
  expect([...writeText(TEXT, encoding)!]).toEqual(bytes)
})

it('says when old Windows text has no such character', () => {
  expect(writeText('→', 'windows-1252')).toBeNull()
  expect(readText(Uint8Array.from([0xef, 0xbb, 0xbf, 0x47, 0x72, 0xfc, 0xdf, 0x65]).buffer)).toEqual({ text: 'Grüße', encoding: 'windows-1252' })
  expect(readText(new ArrayBuffer(0))).toEqual({ text: '', encoding: 'utf-8' })
})

it('keeps the line ends of a file', () => {
  expect(withLineEnds(plainEnds('a\r\nb\r\nc\n') + 'd', 'a\r\nb\r\nc\n')).toBe('a\r\nb\r\nc\r\nd')
  expect(withLineEnds('a\nb', 'no end')).toBe('a\nb')
})
