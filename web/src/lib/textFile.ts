/**
 * The text files of a person: UTF-8 with or without a mark at the start, UTF-16 with one, else Windows-1252, which older
 * Windows programs and the CSV files of Excel use. That last one is a guess, and the tools say so.
 * The server does the same in text_encoding.py.
 */
export type Encoding = 'utf-8' | 'utf-8-sig' | 'utf-16le' | 'utf-16be' | 'windows-1252'
const MARKS = { 'utf-8-sig': [0xef, 0xbb, 0xbf], 'utf-16le': [0xff, 0xfe], 'utf-16be': [0xfe, 0xff], 'utf-8': [], 'windows-1252': [] } satisfies Record<Encoding, number[]>

export function readText(bytes: ArrayBuffer): { text: string; encoding: Encoding } {
  const start = new Uint8Array(bytes, 0, Math.min(3, bytes.byteLength))
  const marked = (['utf-8-sig', 'utf-16le', 'utf-16be'] as const).find(name => MARKS[name].every((byte, i) => start[i] === byte))
  if (marked && marked !== 'utf-8-sig') return { text: new TextDecoder(marked).decode(bytes), encoding: marked }
  try {
    return { text: new TextDecoder('utf-8', { fatal: true }).decode(bytes), encoding: marked ?? 'utf-8' }
  } catch {
    // a program can add lines in another encoding below the mark
    return { text: new TextDecoder('windows-1252').decode(marked ? bytes.slice(3) : bytes), encoding: 'windows-1252' }
  }
}

let codes: Map<string, number> | undefined
/** The file `text` was read from, with another text. `null`: this encoding has no such character. */
export function writeText(text: string, encoding: Encoding): Uint8Array<ArrayBuffer> | null {
  const mark = MARKS[encoding]
  if (encoding === 'windows-1252') {
    codes ??= new Map([...new TextDecoder(encoding).decode(Uint8Array.from({ length: 256 }, (_, i) => i))].map((sign, i) => [sign, i]))
    const bytes = new Uint8Array(text.length)
    for (let i = 0; i < text.length; i++) {
      const code = codes.get(text[i])
      if (code === undefined) return null
      bytes[i] = code
    }
    return bytes
  }
  if (encoding.startsWith('utf-8')) {
    const letters = new TextEncoder().encode(text), bytes = new Uint8Array(mark.length + letters.length)
    bytes.set(mark)
    bytes.set(letters, mark.length)
    return bytes
  }
  const bytes = new Uint8Array(2 + text.length * 2), view = new DataView(bytes.buffer)
  bytes.set(mark)
  for (let i = 0; i < text.length; i++) view.setUint16(2 + i * 2, text.charCodeAt(i), encoding === 'utf-16le')
  return bytes
}

/** The line end most lines of `source` have, for every line of `text`. */
export function withLineEnds(text: string, source: string): string {
  const ends = source.match(/\r\n?|\n/g) ?? []
  const count = (end: string) => ends.filter(e => e === end).length
  const [end] = ['\n', '\r\n', '\r'].sort((a, b) => count(b) - count(a))
  return text.replaceAll('\n', end)
}
export const plainEnds = (text: string) => text.replace(/\r\n?/g, '\n')
