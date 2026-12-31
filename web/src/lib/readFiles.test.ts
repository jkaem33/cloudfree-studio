import { expect, it, vi } from 'vitest'
import { DIKTAT_RATE as rate } from './dictation'
import { countDiff, diffLines } from './diff'
import { joined, sentencesOf, writeDown, type Speakers } from './readFiles'

vi.mock('./mediaLength', () => ({ refuseLong: async () => {} }))
const turn = (start: number, end: number, speaker: number) => ({ start: start * rate, end: end * rate, speaker })

it('writes no sound twice and one person in one line', () => {
  // two people at once: the second turn begins before the first one ends
  expect(joined([turn(0, 20, 1), turn(18, 30, 2), turn(29, 29.8, 1), turn(30.1, 37, 1)]))
    .toEqual([turn(0, 20, 1), { ...turn(20, 30, 2) }, turn(30.1, 37, 1)])
  // one person with pauses, up to the 90 seconds Whisper gets at once
  const talk = Array.from({ length: 60 }, (_, i) => turn(i * 2, i * 2 + 1.4, 1))
  expect(joined(talk)).toEqual([turn(0, 89.4, 1), turn(90, 119.4, 1)])
  expect(talk[0].end).toBe(1.4 * rate)
  expect(joined([])).toEqual([])
})

it('asks nobody who speaks when it is one person', async () => {
  const sound = new Float32Array(5 * rate).map((_, i) => 0.2 * Math.sin(i / 10))
  vi.stubGlobal('AudioContext', class { decodeAudioData = async () => ({ duration: 5, length: sound.length }); close = async () => {} })
  vi.stubGlobal('OfflineAudioContext', class { createBufferSource = () => ({ connect() {}, start() {} }); startRendering = async () => ({ getChannelData: () => sound }) })
  const asked: string[] = []
  vi.stubGlobal('fetch', async (path: string) => {
    asked.push(path)
    return Response.json(path.includes('/speakers') ? { turns: [turn(0, 5, 3)] } : { text: 'Hello.' })
  })
  const write = async (speakers: Speakers) => {
    const out: string[] = []
    await writeDown(new File(['x'], 'a.wav'), { recognizer: 'tiny', speakers, signal: new AbortController().signal, progress: () => {}, add: (text) => out.push(text) })
    return out
  }
  expect(await write({ model: true, count: 1 })).toEqual(['[0 s · Voice 1] Hello.'])
  expect(asked).toHaveLength(1)
  expect(await write({ model: true, count: 0 })).toEqual(['[0 s · Voice 3] Hello.'])
  expect(await write(false)).toEqual(['Hello.'])
  vi.unstubAllGlobals()
})

it('a PDF with two more words differs in one sentence, however its lines break', () => {
  const pdf = new File([], 'Vertrag.PDF'), word = new File([], 'Vertrag.docx')
  const before = 'Vertrag\nDer Mieter verpflichtet sich, die Wohnung pfleglich zu behandeln und Schäden unverzüglich der\nVermieterin zu melden. Schönheitsreparaturen übernimmt der Mieter auf eigene Kosten, soweit\ndies gesetzlich zulässig ist. Die Kosten der Kleinreparaturen trägt der Mieter bis zu einem Betrag\nvon 100 Euro je Einzelfall, höchstens jedoch acht Prozent der Jahresnettokaltmiete.\nUntervermietung bedarf der Zustimmung der Vermieterin.'
  const after = 'Vertrag\nDer Mieter verpflichtet sich, die Wohnung stets sehr pfleglich zu behandeln und Schäden\nunverzüglich der Vermieterin zu melden. Schönheitsreparaturen übernimmt der Mieter auf eigene\nKosten, soweit dies gesetzlich zulässig ist. Die Kosten der Kleinreparaturen trägt der Mieter bis zu\neinem Betrag von 100 Euro je Einzelfall, höchstens jedoch acht Prozent der Jahresnettokaltmiete.\nUntervermietung bedarf der Zustimmung der Vermieterin.'
  const rows = diffLines(sentencesOf(pdf, before), sentencesOf(pdf, after))
  expect(countDiff(rows)).toEqual({ added: 0, removed: 0, changed: 1 })
  expect(rows.flatMap((row) => (row.kind === 'changed' ? row.after.filter((part) => part.changed).map((part) => part.text) : []))).toEqual(['stets sehr '])
  // and the Word file of the same contract is the same text
  const paragraphs = `Vertrag\n${before.slice(8).replace(/\n/g, ' ')}`
  expect(sentencesOf(word, paragraphs)).toBe(sentencesOf(pdf, before))
})

it('a page of a PDF keeps its headings, items and rows, without the page number', () => {
  const pdf = new File([], 'a.pdf')
  const long = 'Die Miete ist am dritten Werktag eines Monats fällig und wird auf das Konto der Vermie-'
  expect(sentencesOf(pdf, `§ 3 Miete\n${long}\nterin überwiesen, siehe Nr. 5 und Abs. 2.\n1. Ein-\n2. Auszug\nMiete 600 €\nSeite 1 von 2\n\n${long.slice(0, -1)}n`))
    .toBe('§ 3 Miete\nDie Miete ist am dritten Werktag eines Monats fällig und wird auf das Konto der Vermieterin überwiesen, siehe Nr. 5 und Abs. 2.\n1. Ein-\n2. Auszug\nMiete 600 €\nDie Miete ist am dritten Werktag eines Monats fällig und wird auf das Konto der Vermien')
  expect(sentencesOf(new File([], 'a.py'), 'eins. Zwei\ndrei')).toBe('eins. Zwei\ndrei')
  expect(sentencesOf(new File([], 'a.xlsx'), 'Haus. Zwei\tdrei')).toBe('Haus. Zwei\tdrei')
})
